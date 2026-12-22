"""Rank fusion and the document-specific policy around the generic vector service."""
import logging
import time

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from ..persistence import vectors


def fuse(*rankings, limit=6):
    """RRF with one vote per list. Alternate sources for deterministic ties."""
    scores = {}
    first = {}
    for source, ranking in enumerate(rankings):
        seen = set()
        for rank, item in enumerate(ranking, 1):
            key = item["chunk_id"]
            if key in seen:
                continue
            seen.add(key)
            scores[key] = scores.get(key, 0) + 1 / (60 + rank)
            first[key] = min(first.get(key, (rank, source)), (rank, source))
    return sorted(scores, key=lambda key: (-scores[key], first[key]))[:limit]


class Retrieval:
    def __init__(self, store, encode, collection):
        self.store, self.encode, self.collection = store, encode, collection
        self.name = collection.name if collection else None
        self.next_poll = 0
        self.errors = set()

    def health(self):
        if not self.collection:
            return "lexical"
        if self.errors:
            if not self.store.settings.vector_fallback:
                raise ServiceError(503, "vector_unavailable")
            return "degraded"
        return "hybrid"

    def manage(self, env, operation):
        ctx = env.current()
        require(ctx, "document_admin", env.workspace)
        if not self.name:
            raise ServiceError(409, "vectors_disabled")
        result = vectors.manage(self.store, ctx, env.workspace, self.name, operation == "reindex")
        return dict(result, collection=self.name)

    def tick(self):
        if not self.collection or time.monotonic() < self.next_poll:
            return
        job, rows = vectors.batch(self.store, self.name, 16)
        if not job:
            self.next_poll = time.monotonic() + 2
            return
        try:
            if job["obsolete"]:
                self.collection.remove(job["tenant_id"], job["version_id"])
            elif rows:
                if not job["cursor_id"]:
                    self.collection.ensure()
                data = self.encode([r["text"] for r in rows],self.collection.timeout)
                self.collection.upsert(job["tenant_id"],job["version_id"],
                    [(r["chunk_id"],v) for r,v in zip(rows,data,strict=True)])
        except ServiceError as exc:
            self.errors.add("index")
            logging.getLogger(__name__).warning("Retrying vector synchronization (%s)",exc.code)
            vectors.checkpoint(self.store,job,failed=True)
            self.next_poll = time.monotonic() + 2
            return
        self.errors.discard("index")
        vectors.checkpoint(self.store,job,cursor=rows[-1]["chunk_id"] if rows else "",more=len(rows)==16)

    def search(self, env, question, lexical):
        ctx = env.current()
        require(ctx, "service_user", env.workspace)
        semantic = []
        if self.collection:
            versions = vectors.visible_versions(self.store,ctx,env.workspace)
            if versions:
                try:
                    vector = self.encode([question],self.collection.timeout)[0]
                    ids = self.collection.search(ctx["tenant_id"],versions,vector)
                    self.errors.discard("search")
                    semantic = vectors.authorized_chunks(self.store,env.current(),env.workspace,ids)
                except ServiceError as exc:
                    if exc.status < 500:
                        raise
                    self.errors.add("search")
                    if not self.store.settings.vector_fallback:
                        raise
                    logging.getLogger(__name__).warning("Using lexical retrieval (%s)",exc.code)
        ids = fuse(lexical, semantic)
        current = env.current()
        require(current, "service_user", env.workspace)
        return vectors.authorized_chunks(self.store,current,env.workspace,ids)
