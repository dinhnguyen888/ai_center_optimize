import json
import re
import time
import unicodedata
import urllib.error
import urllib.request

from ceca_center.models.schemas import ServiceError


def language(question):
    question = unicodedata.normalize("NFC", question)
    if re.search(r"in English|bằng tiếng Anh", question, re.IGNORECASE):
        return "en"
    if re.search(r"in Vietnamese|tiếng Việt", question, re.IGNORECASE):
        return "vi"
    return "vi" if any(ord(c) > 127 and c.isalpha() for c in question) else "en"


def question_with_context(payload):
    question = payload["question"]
    if payload.get("sale_order_id"):
        question += f"\nSaved sale.order ID: {payload['sale_order_id']}."
    return question


def decision_input(question, history, tool_definitions=()):
    prompt = (
        "JSON next_action: answer/ask with answer, tool with tool+arguments, "
        "Never invent tool results. "
        + ("Reply Vietnamese. " if language(question) == "vi" else "Reply English. ")
        + json.dumps(
            {
                "q": question,
                "observations": history,
                "tools": [tool["name"] for tool in tool_definitions],
            },
            ensure_ascii=False,
        )
    )
    schema = {
        "anyOf": [
            {
                "type": "object",
                "properties": {
                    "next_action": {"enum": ["answer", "ask"]},
                    "answer": {"type": "string", "minLength": 1},
                },
                "required": ["next_action", "answer"],
                "additionalProperties": False,
            },
        ],
    }
    for tool in tool_definitions:
        schema["anyOf"].append(
            {
                "type": "object",
                "properties": {
                    "next_action": {"enum": ["tool"]},
                    "tool": {"enum": [tool["name"]]},
                    "arguments": tool["inputSchema"],
                },
                "required": ["next_action", "tool", "arguments"],
                "additionalProperties": False,
            }
        )
    return prompt, schema


class Inference:
    def __init__(self, settings):
        self.settings = settings

    def budget(self):
        try:
            value = json.loads(self.settings.prompt_budget.read_text())
            if (
                not value["passed"]
                or set(value["languages"]) != {"en", "vi"}
                or value["model_digest"] != self.settings.model_digest
            ):
                raise ValueError()
            if not 0 < value["max_utf8_bytes"] <= 1888:
                raise ValueError()
            if (
                not value["max_utf8_bytes"] + value["framing_token_reserve"]
                <= value["max_input_tokens"]
                <= 1952
            ):
                raise ValueError()
            return value
        except (OSError, ValueError, KeyError, TypeError):
            raise ServiceError(503, "prompt_budget_unavailable") from None

    def validate_prompt(self, prompt):
        budget = self.budget()
        if len(prompt.encode()) > budget["max_utf8_bytes"]:
            raise ServiceError(422, "prompt_too_large")
        return budget

    def request(self, path, payload=None, timeout=10):
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            self.settings.ollama_url + path,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=max(0.1, timeout)) as response:
                return json.load(response)
        except TimeoutError:
            raise ServiceError(504, "deadline_exceeded") from None
        except (OSError, ValueError, KeyError, TypeError):
            raise ServiceError(503, "model_unavailable") from None

    def verify(self):
        models = self.request("/api/tags")["models"]
        if not any(
            m.get("name") == self.settings.model
            and m.get("digest") == self.settings.model_digest
            for m in models
        ):
            raise ServiceError(503, "model_digest_mismatch")

    def unload(self, seconds=10):
        self.request(
            "/api/generate", {"model": self.settings.model, "keep_alive": 0}, seconds
        )
        if self.request("/api/ps").get("models"):
            raise ServiceError(503, "unexpected_loaded_model")

    def generate(self, prompt, seconds, output_tokens=96, schema=None, on_delta=None):
        from urllib.request import ProxyHandler, Request, build_opener

        budget = self.validate_prompt(prompt)
        self.verify()
        if seconds <= 0:
            raise ServiceError(504, "deadline_exceeded")
        payload = {
            "model": self.settings.model,
            "prompt": prompt,
            "stream": True,
            "keep_alive": "60s",
            "options": {
                "num_ctx": 2048,
                "num_predict": min(output_tokens, 512),
                "num_thread": 4,
                "temperature": 0,
            },
        }
        if schema is not None:
            payload["format"] = schema
        request = Request(
            self.settings.ollama_url + "/api/generate",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        end, parts, final = time.monotonic() + seconds, [], None
        try:
            with build_opener(ProxyHandler({})).open(
                request, timeout=seconds
            ) as response:
                while True:
                    if time.monotonic() >= end:
                        raise ServiceError(504, "deadline_exceeded")
                    raw = response.readline(65537)
                    if not raw:
                        break
                    if len(raw) > 65536:
                        raise ServiceError(503, "model_frame_limit")
                    frame = json.loads(raw)
                    if frame.get("error"):
                        raise ServiceError(503, "model_unavailable")
                    delta = frame.get("response", "")
                    parts.append(delta)
                    if sum(len(v) for v in parts) > 32000:
                        raise ServiceError(503, "model_output_limit")
                    if delta and on_delta:
                        on_delta(delta)
                    if frame.get("done"):
                        final = frame
                        break
        except ServiceError:
            raise
        except (OSError, ValueError, KeyError, TypeError):
            raise ServiceError(503, "model_unavailable") from None
        if (
            not final
            or final.get("prompt_eval_count", 99999) > budget["max_input_tokens"]
        ):
            raise ServiceError(503, "model_incomplete")
        return "".join(parts)

    def decide(self, question, history, seconds, on_delta=None, tool_definitions=()):
        from ceca_center.models.schemas import Decision
        from ceca_center.services.adapters.prompts import system_prompt

        prompt, schema = decision_input(question, history, tool_definitions)
        prompt = system_prompt(self.settings, "qwen") + "\n" + prompt
        stream = DecisionStream(on_delta) if on_delta else None
        raw = self.generate(
            prompt, seconds, 96, schema, on_delta=stream.feed if stream else None
        )
        try:
            decision = Decision.model_validate_json(raw)
        except ValueError:
            raise ServiceError(503, "decision_invalid") from None
        if stream and decision.next_action in ("answer", "ask"):
            stream.finish(decision.answer)
        return decision


class DecisionStream:
    def __init__(self, emit):
        self.emit, self.raw, self.sent = emit, "", ""

    def feed(self, delta):
        self.raw += delta
        match = re.match(
            r'^\s*\{\s*"next_action"\s*:\s*"(?:answer|ask)"\s*,\s*"answer"\s*:\s*"',
            self.raw,
        )
        if not match:
            return
        value, index = "", match.end()
        while index < len(self.raw):
            char = self.raw[index]
            if char == '"':
                break
            if char == "\\":
                if index + 1 >= len(self.raw):
                    break
                length = 6 if self.raw[index + 1] == "u" else 2
                if index + length > len(self.raw):
                    break
                try:
                    decoded = json.loads('"' + self.raw[index : index + length] + '"')
                except ValueError:
                    return

                if len(decoded) == 1 and 0xD800 <= ord(decoded) <= 0xDBFF:
                    if self.raw[
                        index + length : index + length + 2
                    ] != "\\u" or index + length + 6 > len(self.raw):
                        break
                    try:
                        decoded = json.loads(
                            '"' + self.raw[index : index + length + 6] + '"'
                        )
                    except ValueError:
                        return
                    length += 6
                if any(0xD800 <= ord(c) <= 0xDFFF for c in decoded):
                    return
                value += decoded
                index += length
            else:
                if ord(char) < 32:
                    return
                value += char
                index += 1
        if value.startswith(self.sent):
            self.finish(value)

    def finish(self, value):
        if not value.startswith(self.sent):
            raise ServiceError(503, "decision_stream_mismatch")
        delta = value[len(self.sent) :]
        if delta:
            self.emit(delta)
        self.sent = value
