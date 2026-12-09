"""Qdrant REST vector indexing with SQLite-authoritative document permissions.

RAG retrieves evidence before answering. Qdrant stores vectors/provenance only;
SQLite remains authoritative for current document versions and access grants.
A stale vector can never authorize disclosing revoked source text.
"""

import json
import time
from urllib.request import ProxyHandler, Request, build_opener

from ai_center.services.rag.embeddings import embed
from ai_center.models.schemas import ServiceError


class Vectors:
    """Optional remote vector index; no implicit server installation or fake fallback."""

    def __init__(self, documents):
        """Bind current document metadata and its configured embedding/model client."""
        self.documents, self.store, self.engine = (
            documents,
            documents.store,
            documents.engine,
        )
        self.settings = self.store.settings

    def request(self, method, path, payload, seconds):
        """Send bounded JSON to the configured Qdrant base; return decoded JSON.

        Configuration is operator-owned, never a model URL. Transport/shape failures
        become unavailable; no source content or credentials enter logs.
        """
        if not self.settings.qdrant_url:
            raise ServiceError(503, "qdrant_not_configured")
        try:
            request = Request(
                self.settings.qdrant_url.rstrip("/") + path,
                method=method,
                data=json.dumps(payload).encode() if payload is not None else None,
                headers={"Content-Type": "application/json"},
            )
            with build_opener(ProxyHandler({})).open(
                request, timeout=max(0.01, min(seconds, 30))
            ) as response:
                raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ValueError()
            return json.loads(raw)
        except (OSError, ValueError, TypeError, KeyError):
            raise ServiceError(503, "qdrant_unavailable") from None

    def ensure_collection(self, seconds):
        """Create the configured collection if absent; never replace an existing one.

        Conflicting dimensions fail before indexing. Qdrant is an external configured
        service; this method does not install or start it on the host.
        """
        path = "/collections/" + self.settings.qdrant_collection
        try:
            value = self.request("GET", path, None, seconds)
        except ServiceError:
            self.request("PUT", path, {"vectors": {"size": self.settings.embedding_dimensions, "distance": "Cosine", "on_disk": True}, "on_disk_payload": True}, seconds)
            return
        config = value.get("result", {}).get("config", {}).get("params", {}).get("vectors", {})
        if config.get("size") != self.settings.embedding_dimensions:
            raise ServiceError(503, "embedding_dimension_conflict")

    def index(self, version_id, tenant_id, deadline):
        """Upsert one extracted version before activation, in serialized groups of 16.

        version_id/tenant_id are server-owned. Collection must be pre-created with
        the configured dimensions. A failed index prevents activation; stale points
        remain inaccessible because retrieval rechecks current SQLite metadata.
        """
        self.ensure_collection(deadline-time.time())
        with self.store.connect() as db:
            chunks = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM chunks WHERE version_id=? ORDER BY page_or_section,sequence",
                    (version_id,),
                )
            ]
        for offset in range(0, len(chunks), 16):
            group = chunks[offset : offset + 16]
            vectors = embed(
                self.engine, [r["text"] for r in group], deadline - time.time()
            )
            points = [
                {
                    "id": r["chunk_id"],
                    "vector": v,
                    "payload": {"tenant_id": tenant_id, "version_id": version_id},
                }
                for r, v in zip(group, vectors)
            ]
            self.request(
                "PUT",
                "/collections/" + self.settings.qdrant_collection + "/points?wait=true",
                {"points": points},
                deadline - time.time(),
            )

    def search(self, ctx, company, question, deadline):
        """Filter permitted active versions before vector search and recheck each hit.

        Returns current source chunks only. No inaccessible source text enters a
        model prompt. Query embeddings use the same model as document vectors.
        Result count is capped at six; current grants remain authoritative.
        """
        if company not in ctx["allowed_company_ids"] or not ctx["role_ids"]:
            return []
        placeholders = ",".join("?" for _ in ctx["role_ids"])
        with self.store.connect() as db:
            versions = [
                r[0]
                for r in db.execute(
                    f"""SELECT DISTINCT d.current_version_id FROM knowledge_documents d
              JOIN access_grants g ON g.document_id=d.document_id WHERE d.tenant_id=? AND d.status='active'
              AND g.tenant_id=? AND g.company_id=? AND g.role_id IN ({placeholders})""",
                    (ctx["tenant_id"], ctx["tenant_id"], company, *ctx["role_ids"]),
                )
            ]
        if not versions:
            return []
        vector = embed(self.engine, [question], deadline - time.time())[0]
        result = self.request(
            "POST",
            "/collections/" + self.settings.qdrant_collection + "/points/query",
            {
                "query": vector,
                "filter": {
                    "must": [
                        {"key": "tenant_id", "match": {"value": ctx["tenant_id"]}},
                        {"key": "version_id", "match": {"any": versions}},
                    ]
                },
                "limit": 6,
                "with_payload": False,
            },
            deadline - time.time(),
        )
        points = result.get("result", {}).get("points", [])
        matches = []
        with self.store.connect() as db:
            for point in points:
                row = db.execute(
                    """SELECT c.*,d.document_id,d.display_name FROM chunks c JOIN knowledge_documents d
                  ON d.current_version_id=c.version_id WHERE c.chunk_id=? AND d.tenant_id=? AND d.status='active' """,
                    (str(point["id"]), ctx["tenant_id"]),
                ).fetchone()
                if row and self.documents.citations_allowed(
                    ctx,
                    company,
                    [
                        {
                            "document_id": row["document_id"],
                            "version_id": row["version_id"],
                            "location": row["page_or_section"],
                        }
                    ],
                ):
                    matches.append(dict(row))
        return matches
