"""Chat generation telemetry. Never persist messages or upstream error details."""

import logging
from ceca_center.config import required_option
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation

from starlette.concurrency import run_in_threadpool

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError

from . import persistence as queries

usage = ContextVar("generation_usage", default=None)
observations = ContextVar("evaluation_observations", default=None)


def record_usage(value):
    counts = usage.get()
    if counts is not None and isinstance(value, dict):
        pair = [value.get(k) for k in ("prompt_tokens", "completion_tokens")]
        if all(type(n) is int and 0 <= n < 2**63 for n in pair):
            counts[:] = pair


def cost(provider, counts):
    if None in counts:
        return None
    prefix = "AI_" + provider.upper().replace(".", "_")
    try:
        prices = [
            Decimal(required_option(prefix + "_" + side + "_USD_PER_M")) for side in ("INPUT", "OUTPUT")
        ]
        if all(p.is_finite() and 0 <= p <= 10**9 for p in prices):
            return sum(p * n for p, n in zip(prices, counts)) / 1000000
    except (InvalidOperation, KeyError):
        return None


class Metrics:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            queries.initialize_metrics(db)

    def save(self, values):
        with self.store.connect() as db:
            queries.record_generation(db, values)

    @asynccontextmanager
    async def measure(self, env, provider, model, agent):
        counts = [None, None]
        token = usage.set(counts)
        start, clock = time.time(), time.monotonic()
        error = None
        try:
            yield counts
        except BaseException as exc:
            error = f"http_{exc.status}" if isinstance(exc, ServiceError) else type(exc).__name__
            raise
        finally:
            usage.reset(token)
            if observations.get() is not None:
                observations.get().append(
                    dict(
                        provider=provider,
                        model=model,
                        agent=agent,
                        tokens=list(counts),
                        usd=cost(provider, counts),
                        error=error,
                    )
                )
            try:
                await run_in_threadpool(
                    self.save,
                    (
                        env.tenant,
                        env.workspace,
                        env.subject,
                        provider,
                        model,
                        agent,
                        start,
                        round((time.monotonic() - clock) * 1000),
                        error,
                        *counts,
                        cost(provider, counts),
                    ),
                )
            except Exception:
                logging.getLogger(__name__).warning("Generation metrics unavailable")

    def report(self, env, hours=24):
        ctx = env.current()
        admin = "metrics_admin" in ctx["role_ids"]
        require(ctx, "metrics_admin" if admin else "service_user", env.workspace)
        with self.store.connect() as db:
            return queries.generation_summary(
                db,
                tenant=env.tenant,
                workspace=env.workspace,
                since=time.time() - hours * 3600,
                admin=admin,
                subject=env.subject,
            )
