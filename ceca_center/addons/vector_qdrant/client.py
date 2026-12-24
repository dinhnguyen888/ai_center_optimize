"""Bounded REST client. Only trusted server code selects collections and tenants."""
import json
import re

import httpx

from ceca_center.models.schemas import ServiceError


class Collection:
    def __init__(self, settings, namespace, dimensions, fingerprint):
        self.name = f"{settings.qdrant_collection}_{namespace}_{fingerprint}"
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,180}", self.name):
            raise ValueError("Invalid vector collection")
        self.dimensions = dimensions
        self.url = settings.qdrant_url.rstrip("/") + "/collections/" + self.name
        self.headers = {"api-key": settings.qdrant_api_key} if settings.qdrant_api_key else {}
        self.timeout = settings.vector_timeout_seconds
        self.min_score = settings.qdrant_min_score_percent

    def request(self, method, path="", body=None, *, missing=False, conflict=False):
        try:
            with httpx.stream(method, self.url + path, json=body, headers=self.headers,
                              trust_env=False, timeout=self.timeout) as response:
                if missing and response.status_code == 404:
                    return None
                if conflict and response.status_code == 409:
                    return None
                response.raise_for_status()
                data = bytearray()
                for block in response.iter_bytes(16384):
                    data.extend(block)
                    if len(data) > 1_000_000:
                        raise ValueError
                value = json.loads(data)
                if value["status"] != "ok" or value["result"] is None:
                    raise ValueError
                return value["result"]
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise ServiceError(503, "qdrant_unavailable") from None

    def ensure(self):
        result = self.request("GET", missing=True)
        if result is None:
            self.request("PUT", body={"vectors": {"size": self.dimensions, "distance": "Cosine",
                                                  "on_disk": True}, "on_disk_payload": True}, conflict=True)
            result = self.request("GET")
        try:
            config = result["config"]["params"]["vectors"]
            if config["size"] != self.dimensions or config["distance"] != "Cosine":
                raise ServiceError(503, "embedding_dimension_conflict")
            for key in ("tenant_id", "version_id"):
                if key not in result.get("payload_schema", {}):
                    self.request("PUT", "/index?wait=true", {"field_name": key, "field_schema": "keyword"})
        except (TypeError, KeyError, AttributeError):
            raise ServiceError(503, "qdrant_invalid") from None

    @staticmethod
    def scope(tenant, versions):
        if not tenant or not versions:
            raise ValueError("Vector queries require a tenant and authorized versions")
        return {"must": [{"key": "tenant_id", "match": {"value": tenant}},
                         {"key": "version_id", "match": {"any": list(versions)}}]}

    def upsert(self, tenant, version, items):
        if not tenant or not version:
            raise ValueError("Missing vector scope")
        points = [{"id": key, "vector": vector,
                   "payload": {"tenant_id": tenant, "version_id": version}}
                  for key, vector in items]
        self.request("PUT", "/points?wait=true", {"points": points})

    def remove(self, tenant, version):
        self.request("POST", "/points/delete?wait=true",
                     {"filter": self.scope(tenant, [version])}, missing=True)

    def search(self, tenant, versions, vector, limit=24):
        result = self.request("POST", "/points/query", {
            "query": vector, "filter": self.scope(tenant, versions),
            **({"score_threshold": self.min_score / 100} if self.min_score > -100 else {}),
            "limit": limit, "with_payload": False,
        })
        try:
            return [str(point["id"]) for point in result["points"][:limit]]
        except (KeyError, TypeError):
            raise ServiceError(503, "qdrant_invalid") from None
