import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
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
    chat_requests_per_minute: int = 10
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)
    oauth_session_secret: str = field(default="", repr=False)
    google_allowed_domains: str = ""
    provider_url: str = ""
    provider_model: str = ""
    provider_api_key: str = field(default="", repr=False)
    provider_output_tokens: int = 4096
    knowledge_document_limit: int = 1000
    knowledge_page_limit: int = 10000
    conversation_days: int = 30
    chat_concurrency: int = 2
    chat_context_bytes: int = 48000
    router_model: Path = Path("/var/lib/ai-center/router.json")
    router_threshold: float = 0.70
    router_margin: float = 0.15
    clarification_limit: int = 3
    prompts_dir: Path = Path(__file__).resolve().parent / "prompts"
    mcp_servers: Path = Path("/etc/ai-center/mcp_servers.json")
    remote_input_bytes: int = 64000
    a2a_url: str = "http://127.0.0.1:8000/a2a"
    codex_workers: int = 2
    data_dir: Path = Path("/var/lib/ai-center")
    registry: Path = Path("/var/lib/ai-center/clients.json")
    ollama_url: str = "http://127.0.0.1:11434"
    model: str = "qwen2.5:0.5b-instruct"
    model_digest: str = (
        "a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67"
    )
    prompt_budget: Path = Path("/var/lib/ai-center/prompt-budget.json")
    deadline_seconds: int = 300
    queue_limit: int = 5
    min_memory_mb: int = 500
    job_memory_mb: int = 900
    min_disk_gb: int = 10
    max_upload_bytes: int = 10_000_000
    max_pages: int = 5
    audit_cap_bytes: int = 1_000_000_000
    audit_days: int = 30
    worker_enabled: bool = True
    workflow_enabled: bool = True
    max_tool_rounds: int = 4
    codex_enabled: bool = False
    codex_binary: str = "codex"
    codex_model: str = ""
    codex_home: Path = Path("/var/lib/ai-center/codex")
    codex_context_tokens: int = 0
    codex_output_tokens: int = 4096
    codex_safety_tokens: int = 2048
    delegation_secret: Path = Path("/etc/ai-center/delegation.key")
    odoo_url: str = ""
    odoo_key_file: Path = Path("/etc/ai-center/odoo.key")
    qdrant_api_key: str = field(default="", repr=False)
    qdrant_url: str = ""
    qdrant_collection: str = "ai_documents"
    embedding_model: str = ""
    embedding_dimensions: int = 384
    regex_rules: Path = Path("/etc/ai-center/regex-rules.json")
    collect_samples: bool = False
    sample_days: int = 30
    nightly_enabled: bool = False
    nightly_batch_size: int = 200
    extraction_version: str = "1"

    def __post_init__(self):
        if not 1 <= self.db_pool_size <= 64:
            raise ValueError("AI_DB_POOL_SIZE must be between 1 and 64")
        if self.profile == "generic" and bool(self.qdrant_url) != bool(
            self.embedding_model
        ):
            raise ValueError(
                "Hybrid retrieval requires both Qdrant and an embedding model"
            )
        if self.profile not in {"generic", "odoo"}:
            raise ValueError("Unknown AI profile")
        for address in [
            self.public_url,
            *filter(None, self.cors_origins.split(",")),
            *([self.provider_url] if self.provider_url else []),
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
            self.chat_requests_per_minute,
            self.conversation_days,
            self.chat_concurrency,
            self.provider_output_tokens,
            self.knowledge_document_limit,
            self.knowledge_page_limit,
        ):
            if value <= 0:
                raise ValueError("Generic runtime limits must be positive")
        if (
            not 4096 <= self.chat_context_bytes <= 60000
            or self.conversation_days > 365
            or self.chat_concurrency > 16
            or self.session_seconds > 86400
        ):
            raise ValueError("Generic runtime bounds exceeded")
        if not 0 < self.router_threshold <= 1 or not 0 <= self.router_margin < 1:
            raise ValueError("Invalid routing threshold")
        if not 1 <= self.clarification_limit <= 5 or not 1 <= self.codex_workers <= 3:
            raise ValueError("Invalid conversation/agent limit")
        if not 1024 <= self.remote_input_bytes <= 256000:
            raise ValueError("Invalid remote model budget")
        address = urlsplit(self.a2a_url)
        if (
            address.scheme != "http"
            or address.hostname != "127.0.0.1"
            or not address.port
            or address.path != "/a2a"
            or address.username
            or address.query
            or address.fragment
        ):
            raise ValueError("A2A requires an explicit local endpoint")
        for name in (
            "deadline_seconds",
            "queue_limit",
            "max_pages",
            "max_upload_bytes",
            "audit_cap_bytes",
            "audit_days",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if (
            not 1 <= self.max_tool_rounds <= 12
            or not 1 <= self.nightly_batch_size <= 200
        ):
            raise ValueError("Invalid workflow bounds")
        if self.sample_days < 1 or self.sample_days > 365:
            raise ValueError("Invalid sample retention")
        if (
            self.embedding_dimensions < 1
            or self.codex_context_tokens < 0
            or self.codex_output_tokens < 1
        ):
            raise ValueError("Invalid model bounds")
        for address in (self.odoo_url, self.qdrant_url):
            if address and (
                urlsplit(address).scheme not in ("http", "https")
                or urlsplit(address).username
                or urlsplit(address).password
            ):
                raise ValueError("Invalid configured service URL")
        parsed = urlsplit(self.ollama_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname != "127.0.0.1"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Ollama must use an explicit loopback endpoint")
        for name, ceiling in {
            "deadline_seconds": 300,
            "queue_limit": 5,
            "max_pages": 5,
            "max_upload_bytes": 10_000_000,
            "audit_cap_bytes": 1_000_000_000,
            "audit_days": 30,
        }.items():
            if getattr(self, name) > ceiling:
                raise ValueError(f"{name} exceeds the accepted boundary")

    @classmethod
    def from_env(cls):
        defaults = cls()
        values = {}
        for name in cls.__dataclass_fields__:
            raw = os.environ.get("AI_" + name.upper())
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
        if (
            value.profile == "odoo"
            and (
                value.min_memory_mb < 500
                or value.min_disk_gb < 10
                or value.job_memory_mb < 900
            )
        ) or (
            value.profile == "generic"
            and (
                value.min_memory_mb < 64
                or value.min_disk_gb < 1
                or value.job_memory_mb < 0
            )
        ):
            raise ValueError(
                "Production resource headroom cannot be lowered below "
                "the verified policy"
            )
        for path in (value.data_dir, value.registry, value.prompt_budget):
            if not path.is_absolute():
                raise ValueError("Private deployment paths must be absolute")
        if value.data_dir.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError("Runtime state must be outside the source repository")
        return value
