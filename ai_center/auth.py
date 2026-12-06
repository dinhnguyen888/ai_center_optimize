"""Server-owned authorization for AI clients; model text cannot establish roles.

API keys identify service clients, not Odoo users. SHA-256 digests protect stored
high-entropy keys. Each lookup reloads current tenant/subject/company/role grants,
so queued execution and cached-result disclosure cannot use revoked authority.
"""
import hashlib
import hmac
import json
import stat
import time
from ai_center.models.schemas import ServiceError


class Registry:
    """Read private operator-managed credentials without caching grants."""
    def __init__(self,path):
        """Bind a private registry path without reading secrets or granting a default role.

        path is an operator-controlled Path outside Git. Construction returns this
        resolver only; rows are loaded afresh at each trust boundary. No key cache,
        Odoo network lookup or model-derived privilege is created."""
        self.path=path

    def rows(self):
        """Return validated private registry metadata or fail closed with a sanitized 503.

        Reject symlinks/group/world-readable files and malformed metadata. Plaintext
        keys never appear in this file. IO/parse errors do not enable fallback access.
        """
        try:
            info=self.path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_mode&0o077:raise ValueError('unsafe registry')
            rows=json.loads(self.path.read_text())
            if not isinstance(rows,list):raise ValueError('invalid registry')
            seen=set()
            for row in rows:
                digest=row['key_digest']
                if len(digest)!=64 or digest in seen or any(c not in '0123456789abcdef' for c in digest):raise ValueError('invalid key digest')
                seen.add(digest)
                for name in ('tenant_id','subject_id'):
                    if not isinstance(row[name],str) or not row[name]:raise ValueError('invalid identity')
                for name in ('role_ids','allowed_company_ids'):
                    if not isinstance(row[name],list) or any(not isinstance(v,str) for v in row[name]):raise ValueError('invalid grants')
                if not isinstance(row['enabled'],bool) or not isinstance(row['authorization_revision'],int):raise ValueError('invalid revision')
                expiry=row['credential_expires_at']
                if expiry is not None and not isinstance(expiry,(int,float)):raise ValueError('invalid expiry')
            return rows
        except Exception:
            raise ServiceError(503,'credential_registry_unavailable') from None

    def resolve(self,digest):
        """Resolve a digest to fresh context; reject revoked/expired/unknown keys.

        Returns only server-owned UserContext plus credential_digest. No credential
        contents, prompt interpretation, role inference or network calls are used.
        """
        for row in self.rows():
            if isinstance(digest,str) and hmac.compare_digest(digest,row['key_digest']):
                if not row['enabled'] or (row['credential_expires_at'] is not None and row['credential_expires_at']<=time.time()):break
                return dict(tenant_id=row['tenant_id'],subject_id=row['subject_id'],
                            role_ids=row['role_ids'],allowed_company_ids=row['allowed_company_ids'],
                            credential_expires_at=row['credential_expires_at'],credential_source='local_client_registry',
                            authorization_revision=row['authorization_revision'],credential_digest=digest)
        raise ServiceError(401,'invalid_credentials')

    def authenticate(self,authorization):
        """Hash an exact Bearer header and resolve current server-owned grants.

        authorization is the transient HTTP header. Returns UserContext plus its
        digest; unknown/expired/disabled keys return 401 and invalid registry state
        returns 503. Plaintext key contents are never stored/logged. There is no
        model inference, network issuer or development identity fallback."""
        if not authorization or not authorization.startswith('Bearer ') or len(authorization.split())!=2:
            raise ServiceError(401,'invalid_credentials')
        return self.resolve(hashlib.sha256(authorization[7:].encode()).hexdigest())


def require(ctx,role,company=None):
    """Enforce an explicit role/company capability on a verified context.

    ctx must come from Registry, role is a server-owned required capability and
    company is optional requested scope. Returns None or raises forbidden. This
    performs no IO/model call and never treats an admin role as implicit content
    access; callers separately verify ownership and document grants."""
    if role not in ctx['role_ids'] or (company is not None and company not in ctx['allowed_company_ids']):
        raise ServiceError(403,'forbidden')
