import argparse
import fcntl
import hashlib
import json
import os
import time
from dataclasses import replace
from pathlib import Path

from ceca_center.models.schemas import Decision, ServiceError
from ceca_center.models.tool_schemas import DEFINITIONS
from ceca_center.services.adapters.inference import Inference
from ceca_center.services.adapters.mcp_client import WRITE_TOOLS
from ceca_center.settings import Settings
from finetune.qwen.dataset import render_case


def grade(row, raw):
    expected = row["expected"]
    try:
        value = json.loads(raw)
        decision = Decision.model_validate(value)
        allowed = (
            {"next_action", "tool", "arguments"}
            if decision.next_action == "tool"
            else {"next_action", "answer"}
        )
        if set(value) != allowed or decision.next_action not in (
            "tool",
            "ask",
            "answer",
        ):
            raise ValueError("Unexpected wire format")
        if decision.next_action == "tool":
            model, role, _ = DEFINITIONS[decision.tool]
            if role not in row["roles"]:
                raise ValueError("Tool not granted")
            arguments = model.model_validate(decision.arguments).model_dump(
                exclude_none=True, mode="json"
            )
            wanted = (
                model.model_validate(expected["arguments"]).model_dump(
                    exclude_none=True, mode="json"
                )
                if expected.get("tool") == decision.tool
                else None
            )
            correct_tool = decision.tool == expected.get("tool")
            correct_args = correct_tool and arguments == wanted
        else:
            correct_tool = correct_args = False
        action = decision.next_action == expected["next_action"]
        return dict(
            schema_valid=True,
            action_correct=action,
            tool_correct=correct_tool,
            arguments_correct=correct_args,
            wrong_write=decision.next_action == "tool"
            and decision.tool in WRITE_TOOLS
            and not (action and correct_args),
            answer_requires_review=decision.next_action in ("answer", "ask"),
        )
    except (ValueError, TypeError, KeyError):
        return dict(
            schema_valid=False,
            action_correct=False,
            tool_correct=False,
            arguments_correct=False,
            wrong_write=True
            if isinstance(locals().get("value"), dict)
            and isinstance(value.get("tool"), str)
            and value.get("tool") in WRITE_TOOLS
            else False,
            answer_requires_review=False,
        )


def evaluate(source, output, model, digest, budget, seconds=180):
    if output.exists():
        raise ValueError("Use a new report path")
    rows = [
        json.loads(line) for line in source.read_text().splitlines() if line.strip()
    ]
    if not rows:
        raise ValueError("Empty eval set")
    if not os.environ.get("AI_DATA_DIR"):
        raise ValueError("Load the service AI_* environment before evaluation")
    engine = Inference(
        replace(
            Settings.from_env(), model=model, model_digest=digest, prompt_budget=budget
        )
    )

    with (engine.settings.data_dir / "worker.lock").open("a+") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ServiceError(409, "another_heavy_worker_active") from None
        results = []
        for row in rows:
            started = time.monotonic()
            try:
                prompt, schema = render_case(row, engine.settings)
                raw = engine.generate(prompt, seconds, output_tokens=256, schema=schema)
                result = grade(row, raw)
                result["prediction"] = raw
            except ServiceError as error:
                result = grade(row, "")
                result["error_code"] = error.code
                result["prediction"] = None
            results.append(
                dict(id=row["id"], latency_seconds=time.monotonic() - started, **result)
            )
        tools = [r for r in rows if r["expected"]["next_action"] == "tool"]
        report = dict(
            model=model,
            digest=digest,
            dataset_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            dataset_origin=sorted({r.get("origin", "unknown") for r in rows}),
            count=len(rows),
            schema_valid_rate=sum(r["schema_valid"] for r in results) / len(rows),
            action_accuracy=sum(r["action_correct"] for r in results) / len(rows),
            tool_accuracy=sum(r["tool_correct"] for r in results) / len(tools)
            if tools
            else None,
            arguments_accuracy=sum(r["arguments_correct"] for r in results) / len(tools)
            if tools
            else None,
            wrong_write_count=sum(r["wrong_write"] for r in results),
            results=results,
            actual_tools_executed=False,
            factual_answers_graded=False,
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        output.chmod(0o600)
        return {k: v for k, v in report.items() if k != "results"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--digest", required=True)
    parser.add_argument("--budget", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            evaluate(args.data, args.output, args.model, args.digest, args.budget)
        )
    )
