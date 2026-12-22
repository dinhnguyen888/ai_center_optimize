import os
import re
import shutil
import unicodedata
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError, reference_time

from ..persistence import documents as queries
from ..persistence import schema

STOPWORDS = {
    "how",
    "many",
    "what",
    "which",
    "is",
    "are",
    "the",
    "a",
    "an",
    "of",
    "for",
    "in",
    "to",
    "does",
    "do",
    "can",
    "please",
    "according",
    "have",
    "days",
    "day",
    "bao",
    "nhieu",
    "ngay",
    "la",
    "cua",
    "theo",
    "cho",
    "o",
    "co",
    "nao",
    "hay",
    "vui",
    "long",
    "va",
    "tai",
    "lieu",
    "duoc",
    "so",
}


def folded(value):
    return "".join(
        c for c in unicodedata.normalize("NFD", value.lower()) if unicodedata.category(c) != "Mn"
    ).replace("đ", "d")


class Documents:
    def __init__(self, store, uploads, retrieval):
        self.store, self.uploads, self.retrieval = store, uploads, retrieval
        self.path = store.settings.data_dir / "corpus"
        self.path.mkdir(mode=0o700, exist_ok=True)
        schema.documents(store)

    def validate_grants(self, ctx, grants):
        clean = []
        for grant in grants:
            company, role = grant.get("company_id"), grant.get("role_id")
            if (
                company not in ctx["allowed_company_ids"]
                or not isinstance(role, str)
                or not 0 < len(role) <= 100
            ):
                raise ServiceError(403, "forbidden_grant")
            clean.append({"company_id": company, "role_id": role})
        return clean

    def admin_document(self, ctx, document_id):
        require(ctx, "document_admin")
        row, companies = queries.admin_scope(self.store, ctx, document_id)
        if (
            not row
            or not companies.issubset(set(ctx["allowed_company_ids"]))
            or (not companies and row["owner"] != ctx["subject_id"])
        ):
            raise ServiceError(404, "not_found")
        return dict(row)

    def ingest_payload(self, ctx, body, document_id=None):
        require(ctx, "document_admin", body["company_id"])
        try:
            reference_time(body["request_id"])
        except ValueError:
            raise ServiceError(422, "invalid_request_id") from None
        upload = self.uploads.get(ctx, body["upload_id"], require_working=False)
        if upload["company_id"] != body["company_id"]:
            raise ServiceError(403, "forbidden")
        if document_id:
            current = self.admin_document(ctx, document_id)
            if current["status"] == "withdrawn":
                raise ServiceError(409, "document_withdrawn")
            if body.get("grants") is not None:
                raise ServiceError(422, "use_access_route")
            title = current["display_name"]
            grants = None
            replace = True
        else:
            title = body.get("title")
            if (
                not isinstance(title, str)
                or not title.strip()
                or len(title) > 200
                or body.get("grants") is None
            ):
                raise ServiceError(422, "title_and_explicit_grants_required")
            grants = self.validate_grants(ctx, body["grants"])
            replace = False
            document_id = str(
                uuid5(
                    NAMESPACE_URL,
                    "\0".join((ctx["tenant_id"], ctx["subject_id"], body["request_id"])),
                )
            )
        return {
            "request_id": body["request_id"],
            "kind": "ingest",
            "company_id": body["company_id"],
            "upload_id": upload["upload_id"],
            "upload_content_hash": upload["content_hash"],
            "document_id": document_id,
            "title": title,
            "grants": grants,
            "replace": replace,
        }

    def pages(self, upload):
        if upload["media_type"] != "text/markdown":
            raise ServiceError(415, "markdown_required")
        text = Path(upload["managed_path"]).read_text(encoding="utf-8-sig")
        if not text.strip() or len(text) > 500000:
            raise ServiceError(422, "document_text_limit")
        return [text]

    def ingest(self, job, payload, ctx):
        require(ctx, "document_admin", payload["company_id"])
        upload = self.uploads.get(ctx, payload["upload_id"])
        document_id, version_id = payload["document_id"], job["request_pk"]
        managed = self.path / version_id
        if payload["replace"]:
            self.admin_document(ctx, document_id)
        else:
            self.validate_grants(ctx, payload["grants"])
        queries.stage_version(self.store, ctx, payload, document_id, version_id, managed, upload)
        try:
            texts = self.pages(upload)
            shutil.copyfile(upload["managed_path"], managed)
            managed.chmod(0o600)
            with managed.open("rb") as source:
                os.fsync(source.fileno())
            directory = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            chunks = []
            for page, text in enumerate(texts, 1):
                heading, current, fence, opening = "", [], None, ""
                blocks = []
                for line in text.splitlines(keepends=True):
                    stripped = line.lstrip()
                    marker = re.match(r"(`{3,}|~{3,})", stripped)
                    if marker and fence is None:
                        if current:
                            blocks.append(heading + "".join(current))
                            current = []
                        fence, opening = marker.group(1)[0], marker.group(1)
                        current.append(line)
                    elif fence is not None:
                        current.append(line)
                        if re.fullmatch(
                            re.escape(fence) + "{" + str(len(opening)) + ",}\\s*",
                            stripped,
                        ):
                            blocks.append(heading + "".join(current))
                            current, fence = [], None
                    elif re.match(r"#{1,6}\s", line):
                        if current:
                            blocks.append(heading + "".join(current))
                            current = []
                        heading = line
                    elif not line.strip():
                        if current:
                            blocks.append(heading + "".join(current))
                            current = []
                    else:
                        current.append(line)
                if fence is not None:
                    raise ServiceError(422, "markdown_unclosed_fence")
                if current:
                    blocks.append(heading + "".join(current))
                if not blocks and heading:
                    blocks.append(heading)
                for sequence, piece in enumerate(blocks):
                    if len(piece.encode()) > 8192:
                        raise ServiceError(422, "markdown_block_limit")
                    chunks.append((page, sequence, piece.strip()))
            if not chunks or len(chunks) > 5000:
                raise ServiceError(422, "document_chunk_limit")
            queries.index_chunks(
                self.store, ctx, document_id, version_id, chunks, len(texts), folded
            )
            queries.activate(self.store, ctx, payload, document_id, version_id, job, self.retrieval.name)
            return {
                "document_id": document_id,
                "version_id": version_id,
                "citation": {
                    "document_id": document_id,
                    "version_id": version_id,
                    "location": "page 1",
                },
            }
        except BaseException as error:
            managed.unlink(missing_ok=True)
            queries.fail_version(self.store, payload, document_id, version_id, error)
            raise

    def set_access(self, ctx, document_id, grants):
        self.admin_document(ctx, document_id)
        grants = self.validate_grants(ctx, grants)
        queries.replace_grants(self.store, ctx, document_id, grants)

    def withdraw(self, ctx, document_id):
        self.admin_document(ctx, document_id)
        queries.withdraw(self.store, ctx, document_id)

    def retrieve(self, ctx, company, question):
        if company not in ctx["allowed_company_ids"] or not ctx["role_ids"]:
            return []
        lexical = re.sub(
            r"\b(in english|in vietnamese|bang tieng anh|bang tieng viet)\b",
            " ",
            folded(question),
        )
        terms = list(
            dict.fromkeys(word for word in re.findall(r"\w+", lexical) if word not in STOPWORDS)
        )
        if not terms or (len(terms) > 12 and self.store.settings.profile != "generic"):
            return []
        terms = terms[:12]
        operator = " | " if self.store.settings.profile == "generic" else " & "
        query = operator.join("'" + term + "'" for term in terms)
        return queries.lexical(self.store, ctx, company, query)

    def citations_allowed(self, ctx, company, citations):
        if company not in ctx["allowed_company_ids"] or not ctx["role_ids"]:
            return False
        return queries.citations_allowed(self.store, ctx, company, citations)

    @staticmethod
    def add_origins(env, sources):
        ids = list({s["document_id"] for s in sources})
        rows = env["knowledge.document"].search([("id", "in", ids)], limit=100)
        visible = {r["id"]: r for r in rows}
        for source in sources:
            row = visible.get(source["document_id"])
            if not row or row["current_version_id"] != source["version_id"]:
                raise ServiceError(403, "document_access_changed")
            if row.get("source"):
                source.update(source=row["source"], license=row.get("license"))

    def cleanup(self):
        retired = queries.retire_versions(self.store)
        for version in retired:
            Path(version["managed_path"]).unlink(missing_ok=True)
