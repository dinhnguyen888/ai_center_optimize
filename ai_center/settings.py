"""Validated settings for bounded CPU inference and optical character recognition.

A context is the model's input/output token window; an input budget additionally
limits CPU latency. A digest identifies immutable model contents. OCR runs in a
separate process so its memory and lifetime can be bounded independently.
"""
from dataclasses import dataclass
from pathlib import Path
import os
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    """Deployment limits; private paths must be writable only by the service account."""
    data_dir: Path = Path('/var/lib/ai-center')
    registry: Path = Path('/var/lib/ai-center/clients.json')
    ollama_url: str = 'http://127.0.0.1:11434'
    model: str = 'qwen2.5:0.5b-instruct'
    model_digest: str = 'a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67'
    prompt_budget: Path = Path('/var/lib/ai-center/prompt-budget.json')
    ocr_python: str = '/opt/ai-center/ocr-venv/bin/python'
    ocr_manifest: Path = Path('/var/lib/ai-center/ocr-models.json')
    deadline_seconds: int = 300
    queue_limit: int = 5
    min_memory_mb: int = 500
    job_memory_mb: int = 900
    min_disk_gb: int = 10
    max_upload_bytes: int = 10_000_000
    max_pages: int = 5
    max_pixels: int = 16_000_000
    max_dimension: int = 8000
    audit_cap_bytes: int = 1_000_000_000
    audit_days: int = 30
    worker_enabled: bool = True
    workflow_enabled: bool = True
    max_tool_rounds: int = 4
    codex_enabled: bool = False
    codex_binary: str = 'codex'
    codex_model: str = ''
    codex_home: Path = Path('/var/lib/ai-center/codex')
    codex_context_tokens: int = 0
    codex_output_tokens: int = 4096
    codex_safety_tokens: int = 2048
    delegation_secret: Path = Path('/etc/ai-center/delegation.key')
    odoo_url: str = ''
    odoo_key_file: Path = Path('/etc/ai-center/odoo.key')
    qdrant_url: str = ''
    qdrant_collection: str = 'ai_documents'
    embedding_model: str = ''
    embedding_dimensions: int = 384
    regex_rules: Path = Path('/etc/ai-center/regex-rules.json')
    collect_samples: bool = False
    sample_days: int = 30
    nightly_enabled: bool = False
    nightly_batch_size: int = 200
    extraction_version: str = '1'

    def __post_init__(self):
        """Reject invalid deployment bounds before startup without IO or model loading.

        Checks positive capacities, accepted deadline/queue/upload/audit ceilings
        and the parsed loopback hostname rather than a vulnerable URL prefix.
        Returns nothing; ValueError aborts startup. Explicit test-injected low
        resource limits remain separate from production from_env floor checks."""
        for name in ('deadline_seconds', 'queue_limit', 'max_pages', 'max_upload_bytes',
                     'max_pixels', 'max_dimension', 'audit_cap_bytes', 'audit_days'):
            if getattr(self, name) <= 0:
                raise ValueError(f'{name} must be positive')
        if not 1 <= self.max_tool_rounds <= 12 or not 1 <= self.nightly_batch_size <= 200:
            raise ValueError('Invalid workflow bounds')
        if self.sample_days < 1 or self.sample_days > 365:
            raise ValueError('Invalid sample retention')
        if self.embedding_dimensions < 1 or self.codex_context_tokens < 0 or self.codex_output_tokens < 1:
            raise ValueError('Invalid model bounds')
        for address in (self.odoo_url, self.qdrant_url):
            if address and (urlsplit(address).scheme not in ('http','https') or urlsplit(address).username or urlsplit(address).password):
                raise ValueError('Invalid configured service URL')
        parsed=urlsplit(self.ollama_url)
        if parsed.scheme!='http' or parsed.hostname!='127.0.0.1' or parsed.username is not None or parsed.password is not None or parsed.port is None or parsed.path not in ('','/') or parsed.query or parsed.fragment:
            raise ValueError('Ollama must use an explicit loopback endpoint')
        for name,ceiling in {'deadline_seconds':300,'queue_limit':5,'max_pages':5,'max_upload_bytes':10_000_000,'audit_cap_bytes':1_000_000_000,'audit_days':30}.items():
            if getattr(self,name)>ceiling:raise ValueError(f'{name} exceeds the accepted boundary')

    @classmethod
    def from_env(cls):
        """Resolve AI_* variables without reading prompt/credential contents.

        Returns validated deployment settings. Conversion errors abort startup;
        no privileged identity or permissive resource defaults are injected.
        """
        defaults = cls()
        values = {}
        for name in cls.__dataclass_fields__:
            raw = os.environ.get('AI_' + name.upper())
            if raw is None:
                continue
            old = getattr(defaults, name)
            if isinstance(old,bool) and raw.lower() not in ('true','false'):raise ValueError(f'{name} must be true or false')
            if name=='worker_enabled' and raw.lower()!='true':raise ValueError('Disabling the worker is only allowed by explicit test injection')
            values[name] = (Path(raw) if isinstance(old, Path) else
                            raw.lower() == 'true' if isinstance(old, bool) else
                            int(raw) if isinstance(old, int) else raw)
        value=cls(**values)
        if value.min_memory_mb<500 or value.min_disk_gb<10 or value.job_memory_mb<900:
            raise ValueError('Production resource headroom cannot be lowered below the verified policy')
        for path in (value.data_dir,value.registry,value.prompt_budget,value.ocr_manifest):
            if not path.is_absolute():raise ValueError('Private deployment paths must be absolute')
        if value.data_dir.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError('Runtime state must be outside the source repository')
        return value
