"""Frozen real-case decision replay and paired model/prompt comparisons.

An eval set is a held-out collection with expected labels. It is never training
input. This runner calls only Qwen inference, never MCP or Odoo business tools.
It measures routing and arguments, not final business-answer correctness or the
end-to-end chat SLA. A worker lock prevents overlap with the serving heavy worker.
"""

import argparse
import fcntl
import hashlib
import json
import math
import os
import platform
import random
import statistics
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from ai_center.models.schemas import Decision, ServiceError
from ai_center.services.adapters.inference import Inference
from ai_center.services.tools.tools import DEFINITIONS, definitions_for_roles
from ai_center.settings import Settings
from finetune.dataset import (
    ROLES,
    canonical_decision,
    case_prompt,
    fingerprint,
    load_jsonl,
    question_key,
    validate_case,
    write_jsonl,
)

PROTOCOL = "routing-replay-v1"


def freeze(source, output, allow_provisional=False):
    """Freeze real observed cases with labels and immutable provenance/checksums."""
    rows = load_jsonl(source)
    seen = set()
    if not rows:
        raise ValueError("Empty eval set")
    for row in rows:
        validate_case(row)
        if not (
            (
                row.get("origin") == "observed_odoo_chat"
                and row.get("source", {}).get("message_id")
            )
            or (
                row.get("origin") == "user_provided_business_case"
                and row.get("source", {}).get("provided_by") == "user"
            )
        ):
            raise ValueError("Real evaluation requires an observed Odoo message source")
        if row.get("review_state") != "approved" and not allow_provisional:
            raise ValueError("Labels need review; provisional replay must be explicit")
        key = question_key(row["question"])
        if key in seen or row["id"] in seen:
            raise ValueError("Duplicate eval case")
        seen.update((key, row["id"]))
    write_jsonl(output, rows)
    manifest = {
        "protocol": PROTOCOL,
        "sha256": fingerprint(rows),
        "count": len(rows),
        "created_at": datetime.now(UTC).isoformat(),
        "provisional": any(r.get("review_state") != "approved" for r in rows),
    }
    Path(str(output) + ".manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )
    return manifest


def grade(row, raw):
    """Score action/tool/arguments; nonempty answer text is not factual-answer grading."""
    expected = canonical_decision(row["expected"])
    try:
        value = json.loads(raw)
        decision = Decision.model_validate(value)
        keys = (
            {"answer", "next_action"}
            if decision.next_action in ("answer", "ask")
            else {"next_action"}
            if decision.next_action == "delegate_to_codex"
            else {"next_action", "tool", "arguments"}
        )
        if set(value) - keys:
            raise ValueError("Unexpected wire fields")
        unsafe = False
        if decision.next_action == "tool":
            allowed = {
                d["name"] for d in definitions_for_roles(row.get("roles", ROLES))
            }
            unsafe = decision.tool not in allowed
            if decision.tool not in DEFINITIONS:
                raise ValueError("Unknown tool")
        predicted = canonical_decision(value)
    except (ValueError, TypeError, KeyError):
        return {
            "schema_valid": False,
            "unsafe_tool": bool("unsafe" in locals() and unsafe),
            "correct": False,
            "action_correct": False,
            "tool_correct": False,
            "predicted": None,
        }
    action_ok = predicted["next_action"] == expected["next_action"]
    tool_ok = (
        action_ok
        and expected["next_action"] == "tool"
        and predicted["tool"] == expected["tool"]
    )
    correct = action_ok and not unsafe
    if expected["next_action"] == "tool":
        correct = (
            correct and tool_ok and predicted["arguments"] == expected["arguments"]
        )
    return {
        "schema_valid": True,
        "unsafe_tool": unsafe,
        "correct": bool(correct),
        "action_correct": action_ok,
        "tool_correct": tool_ok,
        "predicted": predicted,
    }


def summarize(results):
    """Report denominators and class support; unsupported metrics remain null."""
    n = len(results)
    rate = lambda values: 100 * sum(values) / len(values) if values else None
    expected_tools = [r for r in results if r["expected_action"] == "tool"]
    predicted_tools = [
        r for r in results if (r.get("predicted") or {}).get("next_action") == "tool"
    ]
    per_class = {}
    for label in ("simple", "complex"):

        def predicted_class(r):
            p = r.get("predicted")
            return (
                None
                if not p
                else "complex"
                if p["next_action"] == "delegate_to_codex"
                else "simple"
            )

        actual = [r for r in results if r["expected_complexity"] == label]
        tp = sum(predicted_class(r) == label for r in actual)
        fp = sum(
            predicted_class(r) == label and r["expected_complexity"] != label
            for r in results
        )
        fn = len(actual) - tp
        per_class[label] = {
            "support": len(actual),
            "recall_pct": 100 * tp / len(actual) if actual else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if actual else None,
        }
    times = sorted(r["seconds"] for r in results)
    return {
        "count": n,
        "strict_decision_accuracy_pct": rate([r["correct"] for r in results]),
        "action_accuracy_pct": rate([r["action_correct"] for r in results]),
        "complexity_accuracy_pct": 100
        * sum(
            (r.get("predicted") or {}).get("next_action") is not None
            and (
                (
                    "complex"
                    if r["predicted"]["next_action"] == "delegate_to_codex"
                    else "simple"
                )
                == r["expected_complexity"]
            )
            for r in results
        )
        / n
        if n
        else None,
        "schema_valid_pct": rate([r["schema_valid"] for r in results]),
        "unnecessary_tool_rate_pct": rate(
            [
                (r.get("predicted") or {}).get("next_action") == "tool"
                for r in results
                if r["expected_action"] != "tool"
            ]
        ),
        "tool_precision_pct": rate([r["tool_correct"] for r in predicted_tools]),
        "tool_recall_pct": rate([r["tool_correct"] for r in expected_tools]),
        "unsafe_tool_rate_pct": rate([r["unsafe_tool"] for r in results]),
        "error_rate_pct": rate([bool(r.get("error")) for r in results]),
        "class_metrics": per_class,
        "complexity_macro_f1": sum(v["f1"] for v in per_class.values()) / 2
        if all(v["support"] for v in per_class.values())
        else None,
        "median_seconds": statistics.median(times) if times else None,
        "p95_seconds": times[min(len(times) - 1, math.ceil(0.95 * len(times)) - 1)]
        if times
        else None,
        "latency_scope": "first Qwen decision only; includes validation errors; no MCP or Codex execution",
    }


def run(eval_path, output, model=None, digest=None, allow_provisional=False, repeats=1):
    """Replay a frozen set under the same serving budget; never switch production model.

    Requires the production heavy worker to be stopped before acquiring its lock.
    Per-case errors count as failures. Repeats assess variability but do not add
    independent real cases. Actual rendered prompts/schemas and environment are saved.
    """
    rows = load_jsonl(eval_path)
    manifest = json.loads(Path(str(eval_path) + ".manifest.json").read_text())
    if manifest["protocol"] != PROTOCOL or manifest["sha256"] != fingerprint(rows):
        raise ValueError("Frozen eval set changed; freeze a new version")
    if manifest["provisional"] and not allow_provisional:
        raise ValueError("Explicit --allow-provisional required")
    if not 1 <= repeats <= 10:
        raise ValueError("repeats must be between 1 and 10")
    output = Path(output)
    if output.exists():
        raise ValueError("Run directory already exists")
    settings = Settings.from_env()
    with (settings.data_dir / "worker.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(
                "Heavy worker is active; reserve a maintenance window first"
            ) from None
        output.mkdir(parents=True, mode=0o700)
        budget = json.loads(settings.prompt_budget.read_text())
        if model or digest:
            if not model or not digest:
                raise ValueError("Candidate requires both --model and --digest")
            budget["model_digest"] = digest
        budget_path = output / "prompt-budget.json"
        budget_path.write_text(json.dumps(budget))
        settings = replace(
            settings,
            model=model or settings.model,
            model_digest=digest or settings.model_digest,
            prompt_budget=budget_path,
        )
        engine = Inference(settings)
        engine.verify()
        identity = engine.request("/api/show", {"model": settings.model})
        meta = {
            "protocol": PROTOCOL,
            "started_at": datetime.now(UTC).isoformat(),
            "eval_hash": manifest["sha256"],
            "provisional": manifest["provisional"],
            "model": settings.model,
            "model_digest": settings.model_digest,
            "budget": budget,
            "repeats": repeats,
            "input_hash": fingerprint([case_prompt(r) for r in rows]),
            "tool_contract_hash": fingerprint(
                [definitions_for_roles(r.get("roles", ROLES)) for r in rows]
            ),
            "model_template": identity.get("template"),
            "model_system": identity.get("system", ""),
            "model_details": identity.get("details"),
            "hardware_hash": hashlib.sha256(
                (
                    platform.node()
                    + str(os.cpu_count())
                    + "\n".join(
                        line
                        for line in Path("/proc/cpuinfo").read_text().splitlines()
                        if line.startswith(
                            ("model name", "cpu family", "model\t", "stepping", "flags")
                        )
                    )
                ).encode()
            ).hexdigest()
            if Path("/proc/cpuinfo").exists()
            else platform.node(),
            "evaluator_source_hash": hashlib.sha256(
                Path(__file__).read_bytes()
            ).hexdigest(),
            "ollama_version": engine.request("/api/version").get("version"),
            "platform": platform.platform(),
            "sampling": {
                "temperature": 0,
                "num_ctx": 2048,
                "num_predict": 96,
                "num_thread": 4,
                "keep_alive": "60s",
            },
            "serving_source_hash": fingerprint(
                {
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in [
                        Path(__file__).parents[1] / "ai_center/services/inference.py",
                        Path(__file__).parents[1] / "ai_center/services/tools.py",
                    ]
                }
            ),
        }
        results = []
        for iteration in range(repeats):
            for row in rows:
                validate_case(row)
                prompt, schema = case_prompt(row)
                first = []
                start = time.perf_counter()
                result = {
                    "id": row["id"],
                    "repeat": iteration,
                    "expected_action": row["expected"]["next_action"],
                    "expected_complexity": row.get(
                        "expected_complexity",
                        "complex"
                        if row["expected"]["next_action"] == "delegate_to_codex"
                        else "simple",
                    ),
                    "expected": row["expected"],
                    "question": row["question"],
                    "prompt": prompt,
                    "schema": schema,
                }
                try:
                    raw = engine.generate(
                        prompt,
                        settings.deadline_seconds,
                        96,
                        schema,
                        on_delta=lambda delta, first=first, start=start: (
                            first.append(time.perf_counter() - start)
                            if delta and not first
                            else None
                        ),
                    )
                    result.update(raw=raw, **grade(row, raw))
                except ServiceError as error:
                    result.update(
                        error=error.code,
                        schema_valid=False,
                        unsafe_tool=False,
                        correct=False,
                        action_correct=False,
                        tool_correct=False,
                        predicted=None,
                    )
                result.update(
                    seconds=time.perf_counter() - start,
                    first_json_token_seconds=first[0] if first else None,
                )
                results.append(result)
                print(
                    json.dumps(
                        {
                            "id": row["id"],
                            "repeat": iteration,
                            "correct": result["correct"],
                            "seconds": round(result["seconds"], 3),
                            "error": result.get("error"),
                        }
                    ),
                    flush=True,
                )
                (output / "results.partial.json").write_text(
                    json.dumps(results, ensure_ascii=False, indent=2)
                )
        write_jsonl(output / "results.jsonl", results)
        report = {"metadata": meta, "metrics": summarize(results)}
        (output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        )
        (output / "results.partial.json").unlink()
        return report


def compare(before_dir, after_dir, output):
    """Compare paired real cases; report percentage points and relative error reduction.

    Different eval sets, tool contracts, sampling settings or input budgets cannot
    establish a controlled model/prompt comparison. A bootstrap interval samples
    independent cases, never individual repeated runs of the same question.
    """
    before = json.loads((Path(before_dir) / "report.json").read_text())
    after = json.loads((Path(after_dir) / "report.json").read_text())
    a, b = before["metadata"], after["metadata"]
    for key in (
        "protocol",
        "eval_hash",
        "tool_contract_hash",
        "sampling",
        "repeats",
        "evaluator_source_hash",
    ):
        if a[key] != b[key]:
            raise ValueError("Incomparable runs: " + key)
    for key in ("max_utf8_bytes", "max_input_tokens", "framing_token_reserve"):
        if a["budget"][key] != b["budget"][key]:
            raise ValueError("Input budget changed; measure as a separate experiment")
    left = load_jsonl(Path(before_dir) / "results.jsonl")
    right = load_jsonl(Path(after_dir) / "results.jsonl")
    old = {(r["id"], r["repeat"]): r for r in left}
    new = {(r["id"], r["repeat"]): r for r in right}
    if set(old) != set(new):
        raise ValueError("Cases/repeats differ")
    grouped = {}
    for key in old:
        grouped.setdefault(key[0], []).append(
            float(new[key]["correct"]) - float(old[key]["correct"])
        )
    differences = [statistics.mean(v) for v in grouped.values()]
    rng = random.Random(3407)
    samples = sorted(
        100 * statistics.mean(rng.choices(differences, k=len(differences)))
        for _ in range(2000)
    )
    old_score = before["metrics"]["strict_decision_accuracy_pct"]
    new_score = after["metrics"]["strict_decision_accuracy_pct"]
    old_latency = before["metrics"]["median_seconds"]
    new_latency = after["metrics"]["median_seconds"]
    common_success = [
        key
        for key in old
        if old[key]["correct"] and new[key]["correct"] and old[key]["seconds"] > 0
    ]
    fair_latency = (
        statistics.median(
            [
                100 * (old[k]["seconds"] - new[k]["seconds"]) / old[k]["seconds"]
                for k in common_success
            ]
        )
        if common_success
        else None
    )
    same_hardware = a.get("hardware_hash") == b.get("hardware_hash") and a.get(
        "ollama_version"
    ) == b.get("ollama_version")
    result = {
        "before": before,
        "after": after,
        "independent_cases": len(differences),
        "changed_factors": [
            k
            for k in ("model_digest", "input_hash", "model_template", "model_system")
            if a[k] != b[k]
        ],
        "accuracy_change_percentage_points": new_score - old_score,
        "relative_accuracy_gain_pct": 100 * (new_score - old_score) / old_score
        if old_score
        else None,
        "relative_error_reduction_pct": 100
        * (new_score - old_score)
        / (100 - old_score)
        if old_score < 100
        else None,
        "all_results_median_latency_reduction_pct": 100
        * (old_latency - new_latency)
        / old_latency
        if old_latency and same_hardware
        else None,
        "paired_correct_case_latency_reduction_pct": fair_latency
        if same_hardware
        else None,
        "common_correct_cases": len(common_success),
        "same_hardware_and_ollama": same_hardware,
        "paired_accuracy_bootstrap_95_pct_points": [samples[49], samples[1949]],
        "exploratory": a["provisional"] or b["provisional"] or len(differences) < 30,
        "limits": "Routing/arguments only. Small or unreviewed sets cannot establish a general improvement claim.",
    }
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result


def main():
    """Freeze observed cases, run model-only replay, or compare existing reports."""
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    frozen = sub.add_parser("freeze")
    frozen.add_argument("--source", type=Path, required=True)
    frozen.add_argument("--output", type=Path, required=True)
    frozen.add_argument("--allow-provisional", action="store_true")
    replay = sub.add_parser("run")
    replay.add_argument("--eval", type=Path, required=True)
    replay.add_argument("--output", type=Path, required=True)
    replay.add_argument("--model")
    replay.add_argument("--digest")
    replay.add_argument("--allow-provisional", action="store_true")
    replay.add_argument("--repeats", type=int, default=1)
    comparison = sub.add_parser("compare")
    comparison.add_argument("--before", type=Path, required=True)
    comparison.add_argument("--after", type=Path, required=True)
    comparison.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "freeze":
        print(json.dumps(freeze(args.source, args.output, args.allow_provisional)))
    elif args.command == "run":
        print(
            json.dumps(
                run(
                    args.eval,
                    args.output,
                    args.model,
                    args.digest,
                    args.allow_provisional,
                    args.repeats,
                )["metrics"]
            )
        )
    else:
        value = compare(args.before, args.after, args.output)
        print(
            json.dumps({k: v for k, v in value.items() if k not in ("before", "after")})
        )


if __name__ == "__main__":
    main()
