"""Original-model provenance and retained rollback identity, without training.

A runtime digest identifies the Ollama model package. A blob SHA-256 separately
identifies weight-file bytes. Acceptance status is evidence, not a promise: an
original release remains candidate until actual service gates pass. No fine-tuned
artifact or training framework is needed to operate the original model.
"""

import json
from datetime import UTC, datetime
from pathlib import Path


def original_manifest(settings, blob_sha256=None, artifact_path=None):
    """Build honest pending original-release metadata without claiming acceptance.

    settings fixes the original model/digest. Optional verified blob hash/path are
    provenance, never guessed upstream tokenizer revisions. Returns a serializable
    manifest with all ModelRelease fields; no IO, model load or promotion occurs.
    A package-embedded tokenizer is identified by package digest because its upstream
    commit is not known. Retain the original artifact even before it is accepted.
    """
    identity = "original-" + settings.model_digest[:12]
    return {
        "release_id": identity,
        "artifact_type": "original",
        "base_revision": "ollama-package:" + settings.model_digest,
        "tokenizer_revision": "embedded-in-package:" + settings.model_digest,
        "digest": settings.model_digest,
        "artifact_path": artifact_path or "ollama://" + settings.model,
        "evaluation_status": "candidate",
        "active_version": None,
        "rollback_reference": settings.model_digest,
        "promotion_history": [],
        "weight_blob_sha256": blob_sha256,
    }


def accept_original(manifest_path, evidence, actor):
    """Record original acceptance only after every current service criterion passes.

    evidence maps SC-002..SC-008 to explicit pass booleans and a report path.
    actor is the operator identity. Returns updated metadata, atomically replacing
    its manifest. Missing/failed gates raise ValueError without promotion. No
    model switch or candidate import occurs; callers retain the original artifact.
    """
    required = {f"SC-{n:03}" for n in range(2, 9)}
    if any(evidence.get(k) is not True for k in required):
        raise ValueError("current release gates not passed")
    path = Path(manifest_path)
    value = json.loads(path.read_text())
    if value["artifact_type"] != "original":
        raise ValueError("not an original release")
    value.update(evaluation_status="passed", active_version=value["release_id"])
    value["promotion_history"].append(
        {
            "previous_digest": None,
            "new_digest": value["digest"],
            "timestamp": datetime.now(UTC).isoformat(),
            "evaluation_report": evidence.get("report"),
            "actor": actor,
        }
    )
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)
    return value
