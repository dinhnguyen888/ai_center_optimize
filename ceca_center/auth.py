import hashlib
import hmac
import json
import stat
import time

from ceca_center.models.schemas import ServiceError


class Registry:
    def __init__(self, path):
        self.path = path

    def rows(self):
        try:
            info = self.path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise ValueError("unsafe registry")
            rows = json.loads(self.path.read_text())
            if not isinstance(rows, list):
                raise ValueError("invalid registry")
            seen = set()
            for row in rows:
                digest = row["key_digest"]
                if (
                    len(digest) != 64
                    or digest in seen
                    or any(c not in "0123456789abcdef" for c in digest)
                ):
                    raise ValueError("invalid key digest")
                seen.add(digest)
                for name in ("tenant_id", "subject_id"):
                    if not isinstance(row[name], str) or not row[name]:
                        raise ValueError("invalid identity")
                for name in ("role_ids", "allowed_company_ids"):
                    if not isinstance(row[name], list) or any(
                        not isinstance(v, str) for v in row[name]
                    ):
                        raise ValueError("invalid grants")
                if not isinstance(row["enabled"], bool) or not isinstance(
                    row["authorization_revision"], int
                ):
                    raise ValueError("invalid revision")
                expiry = row["credential_expires_at"]
                if expiry is not None and not isinstance(expiry, (int, float)):
                    raise ValueError("invalid expiry")
            return rows
        except Exception:
            raise ServiceError(503, "credential_registry_unavailable") from None

    def resolve(self, digest):
        for row in self.rows():
            if isinstance(digest, str) and hmac.compare_digest(
                digest, row["key_digest"]
            ):
                if not row["enabled"] or (
                    row["credential_expires_at"] is not None
                    and row["credential_expires_at"] <= time.time()
                ):
                    break
                return dict(
                    tenant_id=row["tenant_id"],
                    subject_id=row["subject_id"],
                    role_ids=row["role_ids"],
                    allowed_company_ids=row["allowed_company_ids"],
                    credential_expires_at=row["credential_expires_at"],
                    credential_source="local_client_registry",
                    authorization_revision=row["authorization_revision"],
                    credential_digest=digest,
                )
        raise ServiceError(401, "invalid_credentials")

    def authenticate(self, authorization):
        if (
            not authorization
            or not authorization.startswith("Bearer ")
            or len(authorization.split()) != 2
        ):
            raise ServiceError(401, "invalid_credentials")
        return self.resolve(hashlib.sha256(authorization[7:].encode()).hexdigest())


def require(ctx, role, company=None):
    if role not in ctx["role_ids"] or (
        company is not None and company not in ctx["allowed_company_ids"]
    ):
        raise ServiceError(403, "forbidden")
