import json
import time
from urllib.request import ProxyHandler, Request, build_opener

from ceca_center.models.schemas import ServiceError
from ceca_center.addons.knowledge.rag.embeddings import embed


class Vectors:
    def __init__(self, documents):
        self.documents, self.store, self.engine = (
            documents,
            documents.store,
            documents.engine,
        )
        self.settings = self.store.settings

    def request(self, method, path, payload, seconds):
        if not self.settings.qdrant_url:
            raise ServiceError(503, "qdrant_not_configured")
        try:
            request = Request(
                self.settings.qdrant_url.rstrip("/") + path,
                method=method,
                data=json.dumps(payload).encode() if payload is not None else None,
                headers={
                    "Content-Type": "application/json",
                    **(
                        {"api-key": self.settings.qdrant_api_key}
                        if self.settings.qdrant_api_key
                        else {}
                    ),
                },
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
        path = "/collections/" + self.settings.qdrant_collection
        try:
            value = self.request("GET", path, None, seconds)
        except ServiceError:
            self.request(
                "PUT",
                path,
                {
                    "vectors": {
                        "size": self.settings.embedding_dimensions,
                        "distance": "Cosine",
                        "on_disk": True,
                    },
                    "on_disk_payload": True,
                },
                seconds,
            )
            return
        config = (
            value.get("result", {})
            .get("config", {})
            .get("params", {})
            .get("vectors", {})
        )
        if config.get("size") != self.settings.embedding_dimensions:
            raise ServiceError(503, "embedding_dimension_conflict")

    def index(self, version_id, tenant_id, deadline):
        self.ensure_collection(deadline - time.time())
        with self.store.connect() as db:
            chunks = [
                dict(r)
                for r in db.execute(
                    (
                        "SELECT * FROM chunks WHERE version_id=%s ORDER BY "
                        "page_or_section,sequence"
                    ),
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
        if company not in ctx["allowed_company_ids"] or not ctx["role_ids"]:
            return []
        placeholders = ",".join("%s" for _ in ctx["role_ids"])
        with self.store.connect() as db:
            versions = [
                r[0]
                for r in db.execute(
                    f"""SELECT DISTINCT d.current_version_id FROM knowledge_documents d
JOIN access_grants g ON g.document_id=d.document_id WHERE d.tenant_id=%s AND
              d.status= 'active'
              AND g.tenant_id=%s AND g.company_id=%s AND g.role_id IN ({placeholders})""",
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
                    """SELECT c.*,d.document_id,d.display_name FROM chunks c
              JOIN knowledge_documents d
ON d.current_version_id=c.version_id WHERE c.chunk_id=%s AND d.tenant_id=%s AND
              d.status= 'active' """,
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
