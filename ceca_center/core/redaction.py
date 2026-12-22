"""Filter sensitive fields before sharing feedback or dataset records."""

import re


def redact(value):
    if isinstance(value, dict):
        return {
            k: redact(v)
            for k, v in value.items()
            if not any(
                x in k.lower()
                for x in (
                    "secret",
                    "password",
                    "credential",
                    "authorization",
                    "actor_proof",
                    "api_key",
                )
            )
        }
    if isinstance(value, list):
        return [redact(v) for v in value[:100]]
    if isinstance(value, str):
        value = re.sub(r"(?i)Bearer\s+\S+", "[REDACTED]", value)
        value = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", "[EMAIL]", value)
        return value[:16000]
    return value
