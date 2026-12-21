import json
import subprocess
import sys

from ceca_center.models.schemas import ServiceError


def extract(settings, rule, text, seconds):
    if not isinstance(text, str) or len(text.encode()) > 16384:
        raise ServiceError(422, "regex_input_limit")
    try:
        rules = json.loads(settings.regex_rules.read_text())
        pattern = rules[rule]
        if not isinstance(pattern, str) or len(pattern) > 512:
            raise ValueError()
        command = [
            sys.executable,
            "-I",
            "-c",
            (
                "import json,re,sys; v=json.load(sys.stdin); "
                'print(json.dumps({"matches":[m.group(0) for m in '
                'list(re.finditer(v["pattern"],v["text"]))[:100]]}))'
            ),
        ]
        result = subprocess.run(
            command,
            input=json.dumps({"pattern": pattern, "text": text}),
            text=True,
            capture_output=True,
            timeout=max(0.01, min(seconds, 2)),
            check=True,
        )
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        raise ServiceError(504, "regex_timeout") from None
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError):
        raise ServiceError(422, "regex_rule_unavailable") from None
