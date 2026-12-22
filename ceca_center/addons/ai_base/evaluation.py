"""Addon-owned text regression cases. Reports omit prompts, responses and credentials."""

import hashlib
import time
from dataclasses import dataclass
from uuid import uuid4

from psycopg.types.json import Jsonb
from starlette.concurrency import run_in_threadpool

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError

from . import persistence as queries
from .metrics import observations


@dataclass(frozen=True)
class Case:
    name: str
    agent: str
    inputs: dict
    contains: tuple[str, ...]
    excludes: tuple[str, ...] = ()


class Evaluations:
    def __init__(self, registry):
        self.registry = registry
        self.suites = {}
        with registry.store.connect() as db:
            queries.initialize_evaluations(db)

    def add(self, name, cases):
        cases = tuple(cases)
        if (
            not name
            or name in self.suites
            or not 1 <= len(cases) <= 50
            or len({c.name for c in cases}) != len(cases)
        ):
            raise ValueError("Invalid evaluation suite")
        for case in cases:
            entry = self.registry.ai.entries.get(("agent", case.agent))
            if (
                not entry
                or not case.name
                or not case.contains
                or not isinstance(case.contains, tuple)
                or not isinstance(case.excludes, tuple)
                or not all(isinstance(v, str) and v.strip() for v in case.contains + case.excludes)
                or {"request_id", "conversation_id"} & case.inputs.keys()
            ):
                raise ValueError("Invalid evaluation case")
            entry.schema.model_validate(case.inputs, strict=True, extra="forbid")
        self.suites[name] = cases

    def history(self, env, suite):
        require(env.current(), "ai_evaluator", env.workspace)
        with self.registry.store.connect() as db:
            return queries.evaluation_history(db, env.tenant, env.workspace, env.subject, suite)

    def save(self, env, suite, report):
        require(env.current(), "ai_evaluator", env.workspace)
        with self.registry.store.connect() as db:
            queries.save_evaluation(
                db,
                report_id=report["id"],
                tenant=env.tenant,
                workspace=env.workspace,
                subject=env.subject,
                suite=suite,
                report=Jsonb(report),
            )

    def compare(self, env, suite):
        history = self.history(env, suite)
        if len(history) < 2:
            raise ServiceError(409, "two_evaluations_required")
        latest, baseline = (item["report"] for item in history[:2])
        before = {row["case"]: row for row in baseline["cases"]}
        after = {row["case"]: row for row in latest["cases"]}
        shared = sorted(before.keys() & after.keys())
        return {
            "baseline": baseline["id"],
            "latest": latest["id"],
            "regressions": [k for k in shared if before[k]["passed"] and not after[k]["passed"]],
            "improvements": [k for k in shared if not before[k]["passed"] and after[k]["passed"]],
            "added": sorted(after.keys() - before.keys()),
            "removed": sorted(before.keys() - after.keys()),
            "changes": [
                {
                    "case": k,
                    "elapsed_delta_ms": after[k]["elapsed_ms"] - before[k]["elapsed_ms"],
                    "prompt_changed": before[k]["prompt_hash"] != after[k]["prompt_hash"],
                    "before": before[k]["calls"],
                    "after": after[k]["calls"],
                }
                for k in shared
            ],
        }

    async def run(self, env, suite):
        catalog = self.registry.ai
        require(await run_in_threadpool(env.current), "ai_evaluator", env.workspace)
        if suite not in self.suites:
            raise ServiceError(404, "unknown_suite")
        rows = []
        for case in self.suites[suite]:
            require(await run_in_threadpool(env.current), "ai_evaluator", env.workspace)
            calls = []
            token = observations.set(calls)
            started = time.monotonic()
            error = None
            passed = False
            try:
                result = await catalog.call(env, "agent", case.agent, dict(case.inputs))
                answer = result["answer"].casefold()
                passed = all(s.casefold() in answer for s in case.contains) and not any(
                    s.casefold() in answer for s in case.excludes
                )
            except ServiceError as exc:
                if exc.status in (401, 403):
                    raise
                error = f"http_{exc.status}"
            finally:
                observations.reset(token)
            for call in calls:
                if call["usd"] is not None:
                    call["usd"] = str(call["usd"])
            prompt = catalog.prompts.get(catalog.agent_prompts.get(case.agent))
            rows.append(
                dict(
                    case=case.name,
                    agent=case.agent,
                    passed=passed,
                    error=error,
                    prompt_hash=hashlib.sha256(prompt.encode()).hexdigest() if prompt else None,
                    elapsed_ms=round((time.monotonic() - started) * 1000),
                    calls=calls,
                )
            )
        report = dict(
            id=str(uuid4()),
            suite=suite,
            passed=sum(r["passed"] for r in rows),
            total=len(rows),
            cases=rows,
        )
        await run_in_threadpool(self.save, env, suite, report)
        return report
