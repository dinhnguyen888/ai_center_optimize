"""Addon-owned text regression cases. Reports omit prompts, responses and credentials."""

import hashlib
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import uuid4

from psycopg.types.json import Jsonb
from starlette.concurrency import run_in_threadpool

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError

from . import persistence as queries
from .metrics import observations

_fingerprints = ContextVar("evaluation_fingerprints", default=None)


def grade(case, result):
    """Compare fixture labels against actual numbered sources, never their rank alone."""
    answer = result["answer"].casefold()
    checks = {
        "contains": all(s.casefold() in answer for s in case.contains),
        "excludes": not any(s.casefold() in answer for s in case.excludes),
    }
    if case.expect_no_evidence:
        checks["abstained"] = False
    if case.cited_titles:
        expected = set(case.cited_titles)
        sources = result.get("sources", [])
        # Ambiguous titles cannot identify the expected document.
        by_title = {}
        positions = {}
        for i, source in enumerate(sources, 1):
            if not source.get("inherited"):
                by_title.setdefault(source["title"], set()).add(source["document_id"])
                positions[str(i)] = source["title"]
        checks["retrieved"] = all(len(by_title.get(title, ())) == 1 for title in expected)
        cited = {positions.get(index) for index in re.findall(r"\[([0-9]+)\]", answer)}
        checks["citations"] = checks["retrieved"] and cited == expected
        if case.cited_claims:
            # Strict fixture format: one or more facts followed by their [n].
            fragments = re.findall(r"([^\[\]]*)\[([0-9]+)\]", answer)
            checks["attribution"] = all(
                {positions.get(index) for text, index in fragments
                 if re.search(r"(?<!\w)" + re.escape(fact.casefold()) + r"(?!\w)", text)}
                == {title} for fact, title in case.cited_claims
            )
    return checks


def summarize(rows):
    names = sorted({key for row in rows for key in row["checks"]})
    return {
        name: {
            "passed": sum(row["checks"].get(name, False) for row in rows),
            "total": sum(name in row["checks"] for row in rows),
        }
        for name in names
    }


@dataclass(frozen=True)
class Case:
    name: str
    agent: str
    inputs: dict
    contains: tuple[str, ...]
    excludes: tuple[str, ...] = ()
    cited_titles: tuple[str, ...] = ()
    expect_no_evidence: bool = False
    cited_claims: tuple[tuple[str, str], ...] = ()


class Evaluations:
    @staticmethod
    def observe(*, prompt=None, embedding=None):
        target = _fingerprints.get()
        if target is not None:
            for key, value in (("prompt_hash", prompt), ("embedding_hash", embedding)):
                if value is not None:
                    target[key] = hashlib.sha256(value.encode()).hexdigest()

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
                or type(case.expect_no_evidence) is not bool
                or (not case.contains and not case.expect_no_evidence)
                or (case.expect_no_evidence and (case.contains or case.excludes or case.cited_titles))
                or not isinstance(case.contains, tuple)
                or not isinstance(case.excludes, tuple)
                or not isinstance(case.cited_titles, tuple)
                or not isinstance(case.cited_claims, tuple)
                or not all(isinstance(pair, tuple) and len(pair) == 2
                           and pair[0] in case.contains and pair[1] in case.cited_titles
                           for pair in case.cited_claims)
                or not all(isinstance(v, str) and v.strip()
                           for v in case.contains + case.excludes + case.cited_titles)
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
            "scores_before": baseline.get("scores", {}),
            "scores_after": latest.get("scores", {}),
            "regressions": [k for k in shared if before[k]["passed"] and not after[k]["passed"]],
            "improvements": [k for k in shared if not before[k]["passed"] and after[k]["passed"]],
            "added": sorted(after.keys() - before.keys()),
            "removed": sorted(before.keys() - after.keys()),
            "changes": [
                {
                    "case": k,
                    "elapsed_delta_ms": after[k]["elapsed_ms"] - before[k]["elapsed_ms"],
                    "prompt_changed": before[k]["prompt_hash"] != after[k]["prompt_hash"],
                    "embedding_changed": before[k].get("embedding_hash") != after[k].get("embedding_hash"),
                    "model_changed": [c.get("model") for c in before[k]["calls"]]
                                     != [c.get("model") for c in after[k]["calls"]],
                    "checks_before": before[k].get("checks", {}),
                    "checks_after": after[k].get("checks", {}),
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
            fingerprints = {}
            trace = _fingerprints.set(fingerprints)
            started = time.monotonic()
            error = None
            checks = {}
            try:
                result = await catalog.call(env, "agent", case.agent, dict(case.inputs))
                checks = grade(case, result)
            except ServiceError as exc:
                if exc.status in (401, 403):
                    raise
                if (case.expect_no_evidence and exc.status == 422
                        and exc.code == "insufficient_evidence" and not calls):
                    checks = {"abstained": True}
                else:
                    error = f"http_{exc.status}"
            finally:
                _fingerprints.reset(trace)
                observations.reset(token)
            for call in calls:
                if call["usd"] is not None:
                    call["usd"] = str(call["usd"])
            prompt = catalog.prompts.get(catalog.agent_prompts.get(case.agent))
            rows.append(
                dict(
                    case=case.name,
                    agent=case.agent,
                    passed=bool(checks) and all(checks.values()),
                    checks=checks,
                    error=error,
                    prompt_hash=fingerprints.get("prompt_hash") or (
                        hashlib.sha256(prompt.encode()).hexdigest() if prompt else None
                    ),
                    embedding_hash=fingerprints.get("embedding_hash"),
                    elapsed_ms=round((time.monotonic() - started) * 1000),
                    calls=calls,
                )
            )
        report = dict(
            id=str(uuid4()),
            suite=suite,
            passed=sum(r["passed"] for r in rows),
            total=len(rows),
            scores=summarize(rows),
            cases=rows,
        )
        await run_in_threadpool(self.save, env, suite, report)
        return report
