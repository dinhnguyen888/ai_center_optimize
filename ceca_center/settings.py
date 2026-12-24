from ceca_center.config import deployment_defaults, option, validate_deployment
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from ceca_center.core.settings import compose


@dataclass(frozen=True)
class CoreSettings:
    profile: str = "generic"
    addons: str = "feedback,datasets"
    database_url: str = field(default="", repr=False)
    db_pool_size: int = 8
    public_url: str = "http://localhost:8000"
    allowed_hosts: str = "localhost,127.0.0.1,testserver"
    cors_origins: str = ""
    cookie_secure: bool = True
    session_seconds: int = 28800
    api_requests_per_minute: int = 60
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)
    oauth_session_secret: str = field(default="", repr=False)
    google_allowed_domains: str = ""
    data_dir: Path = Path("/var/lib/ai-center")
    registry: Path = Path("/var/lib/ai-center/clients.json")
    deadline_seconds: int = 300
    queue_limit: int = 5
    min_memory_mb: int = 500
    job_memory_mb: int = 900
    min_disk_gb: int = 10
    audit_cap_bytes: int = 1_000_000_000
    audit_days: int = 30
    worker_enabled: bool = True

    def __post_init__(self):
        if not 1 <= self.db_pool_size <= 64:
            raise ValueError("AI_DB_POOL_SIZE must be between 1 and 64")
        if self.profile != "generic":
            raise ValueError("Unknown AI profile")
        for address in [
            self.public_url,
            *filter(None, self.cors_origins.split(",")),
        ]:
            parsed = urlsplit(address)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("Invalid public/provider origin")
            if parsed.scheme != "https" and parsed.hostname not in {
                "localhost",
                "127.0.0.1",
                "::1",
            }:
                raise ValueError("HTTP is allowed only for loopback development")
        if not self.cookie_secure and urlsplit(self.public_url).hostname not in {
            "localhost",
            "127.0.0.1",
            "::1",
        }:
            raise ValueError("Public sessions require secure cookies")
        if self.google_client_id and (
            not self.google_client_secret or len(self.oauth_session_secret) < 32
        ):
            raise ValueError(
                "Google login requires its secret and a stable OAuth session secret of at least 32 characters"
            )
        if "*" in self.cors_origins or "*" in self.allowed_hosts:
            raise ValueError("Explicit origins and hosts required")
        for value in (
            self.session_seconds,
            self.api_requests_per_minute,
        ):
            if value <= 0:
                raise ValueError("Generic runtime limits must be positive")
        if self.session_seconds > 86400:
            raise ValueError("Generic runtime bounds exceeded")
        for name in (
            "deadline_seconds",
            "queue_limit",
            "audit_cap_bytes",
            "audit_days",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        for name, ceiling in {
            "deadline_seconds": 300,
            "queue_limit": 5,
            "audit_cap_bytes": 1_000_000_000,
            "audit_days": 30,
        }.items():
            if getattr(self, name) > ceiling:
                raise ValueError(f"{name} exceeds the accepted boundary")

    @classmethod
    def from_env(cls):
        if option("AI_ADDONS_PATH", "").strip():
            from ceca_center.core.discovery import addon_paths, discover

            paths = addon_paths()
            discover(paths)
            cls = compose(CoreSettings, paths=paths, validator=validate_deployment)
        defaults = cls()
        values = {}
        deployment = deployment_defaults()
        for name in cls.__dataclass_fields__:
            key = "AI_" + name.upper()
            raw = option(key, deployment.get(key))
            if raw is None:
                continue
            old = getattr(defaults, name)
            if isinstance(old, bool) and raw.lower() not in ("true", "false"):
                raise ValueError(f"{name} must be true or false")
            if name == "worker_enabled" and raw.lower() != "true":
                raise ValueError(
                    "Disabling the worker is only allowed by explicit test injection"
                )
            values[name] = (
                Path(raw)
                if isinstance(old, Path)
                else raw.lower() == "true"
                if isinstance(old, bool)
                else int(raw)
                if isinstance(old, int)
                else float(raw)
                if isinstance(old, float)
                else raw
            )
        value = cls(**values)
        if value.min_memory_mb < 64 or value.min_disk_gb < 1 or value.job_memory_mb < 0:
            raise ValueError(
                "Production resource headroom cannot be lowered below "
                "the verified policy"
            )
        for path in (value.data_dir, value.registry):
            if not path.is_absolute():
                raise ValueError("Private deployment paths must be absolute")
        if value.data_dir.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError("Runtime state must be outside the source repository")
        return value


# Literal declarations preserve the existing constructor and dataclasses.replace API.
Settings = compose(CoreSettings, validator=validate_deployment)
