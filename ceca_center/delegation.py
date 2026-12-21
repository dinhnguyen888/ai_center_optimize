import base64
import hashlib
import hmac
import json
import stat
import time

from ceca_center.models.schemas import ServiceError


def secret(path):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ValueError()
        value = path.read_bytes().strip()
        if len(value) < 32:
            raise ValueError()
        return value
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ServiceError(503, "delegation_key_unavailable") from None


def sign(value, key):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    body = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return body + "." + hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def verify(token, key):
    try:
        if len(token) > 8192:
            raise ValueError()
        body, signature = token.split(".")
        if not hmac.compare_digest(
            signature, hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
        ):
            raise ValueError()
        value = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        now = time.time()
        if (
            not now - 1800 <= value["iat"] <= now + 30
            or not now < value["exp"] <= value["iat"] + 1800
        ):
            raise ValueError()
        return value
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ServiceError(403, "invalid_actor_delegation") from None


def actor_context(base, token, settings):
    if not token:
        return base
    if "odoo_bridge" not in base["role_ids"]:
        raise ServiceError(403, "delegation_not_allowed")
    actor = verify(token, secret(settings.delegation_secret))
    if actor.get("aud") != "ai-service" or actor.get("tenant_id") != base["tenant_id"]:
        raise ServiceError(403, "invalid_actor_delegation")
    uid = actor.get("uid")
    if not isinstance(uid, int) or uid < 2:
        raise ServiceError(403, "invalid_actor_delegation")
    companies = [str(v) for v in actor.get("company_ids", [])]
    roles = actor.get("role_ids", [])
    if not isinstance(roles, list) or any(not isinstance(v, str) for v in roles):
        raise ServiceError(403, "invalid_actor_delegation")
    return dict(
        base,
        subject_id=f"odoo:{uid}",
        role_ids=sorted(set(roles) & set(base["role_ids"])),
        allowed_company_ids=sorted(set(companies) & set(base["allowed_company_ids"])),
        odoo_uid=uid,
        actor_proof=token,
    )
