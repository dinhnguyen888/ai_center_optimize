"""Import an explicitly licensed local Markdown corpus through the public API."""

import argparse
import json
import stat
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def load_manifest(path):
    root = path.resolve().parent
    manifest = json.loads(path.read_text())
    if (
        manifest.get("schema") != "ai-center.knowledge.v1"
        or not isinstance(manifest.get("items"), list)
        or len(manifest["items"]) > 100
    ):
        raise ValueError("Expected ai-center.knowledge.v1 with at most 100 items")
    result = []
    for row in manifest["items"]:
        source = (root / row["path"]).resolve()
        if (
            not source.is_relative_to(root)
            or source.suffix.lower() != ".md"
            or source.stat().st_size > 48000
        ):
            raise ValueError(
                "Corpus files must be Markdown inside the manifest directory, at most 48 KB"
            )
        result.append(
            {
                "title": row["title"],
                "markdown": source.read_text(encoding="utf-8"),
                "source": row["source"],
                "license": row["license"],
            }
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="CECA Center public origin")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--key-file", required=True, type=Path)
    parser.add_argument("--workspace", default="default")
    parser.add_argument("--wait", action="store_true")
    args = parser.parse_args()
    parsed = urlsplit(args.url)
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        parser.error("Use HTTPS or a loopback development origin")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        parser.error("Origin cannot contain credentials, query or fragment")
    info = args.key_file.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        parser.error("Key file must be a regular file with mode 0600")
    records = load_manifest(args.manifest)
    key = args.key_file.read_text().strip()
    with httpx.Client(
        base_url=args.url.rstrip("/"),
        headers={"Authorization": "Bearer " + key},
        timeout=30,
        trust_env=False,
    ) as client:
        for record in records:
            response = client.post(
                "/api/v1/knowledge", json={**record, "workspace_id": args.workspace}
            )
            response.raise_for_status()
            receipt = response.json()
            print(json.dumps(receipt), flush=True)
            if args.wait:
                deadline = time.monotonic() + 310
                while time.monotonic() < deadline:
                    result = client.get("/api/v1/ai/requests/" + receipt["request_id"])
                    result.raise_for_status()
                    value = result.json()
                    if value["state"] not in {"queued", "running"}:
                        if value["state"] != "succeeded":
                            raise SystemExit(
                                "Ingestion failed: " + str(value.get("error"))
                            )
                        break
                    time.sleep(1)
                else:
                    raise SystemExit(
                        "Ingestion did not finish before the import deadline"
                    )


if __name__ == "__main__":
    main()
