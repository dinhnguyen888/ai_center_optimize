import csv
import hashlib
import io
import json
import time
import zipfile
from collections import Counter
from pathlib import Path
from uuid import uuid4

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, Protection
from openpyxl.worksheet.datavalidation import DataValidation
from pydantic import ValidationError

from ceca_center.auth import require
from ceca_center.models.schemas import Decision, ServiceError
from ceca_center.models.tool_schemas import DEFINITIONS
from ceca_center.services.adapters.inference import question_with_context
from ceca_center.services.rag.documents import Documents
from ceca_center.services.tools.training_samples import redact

COLUMNS = {
    "Router": [
        "entry_id",
        "sample_id",
        "source_revision",
        "group",
        "split",
        "question",
        "predicted_label",
        "correct_label",
        "review_state",
        "note",
    ],
    "Qwen": [
        "entry_id",
        "sample_id",
        "source_revision",
        "group",
        "split",
        "question",
        "roles",
        "tool_names",
        "observations",
        "data_status",
        "correct_action",
        "correct_tool",
        "correct_arguments",
        "correct_answer",
        "review_state",
        "note",
    ],
}
EDITABLE = {
    "correct_label",
    "correct_action",
    "correct_tool",
    "correct_arguments",
    "correct_answer",
    "review_state",
    "note",
}
LABELS = {"simple", "hard", "very_hard"}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Datasets:
    registry = None
    def __init__(self, store):
        self.store = store

    def source(self, db, ctx, sample_id):
        row = db.execute(
            "SELECT s.*,r.payload FROM training_samples s JOIN requests r "
            "ON r.request_pk=s.request_pk WHERE s.sample_id=%s AND s.tenant_id=%s "
            "AND s.expires_at>%s AND s.review_state!='rejected'",
            (sample_id, ctx["tenant_id"], time.time()),
        ).fetchone()
        if not row:
            raise ServiceError(409, "dataset_source_unavailable")
        require(ctx, "dataset_admin", row["company_id"])
        content, payload = json.loads(row["content"]), json.loads(row["payload"])
        citations = content.get("citations", [])
        if citations and not Documents(self.store, None, None).citations_allowed(
            ctx, row["company_id"], citations
        ):
            raise ServiceError(403, "dataset_source_access_changed")

        root, seen = row["request_pk"], set()
        while payload.get("reply_to"):
            if root in seen or len(seen) >= 100:
                raise ServiceError(409, "dataset_conversation_invalid")
            seen.add(root)
            previous = db.execute(
                "SELECT request_pk,payload FROM requests WHERE tenant_id=%s "
                "AND subject_id=%s AND request_id=%s",
                (row["tenant_id"], row["subject_id"], payload["reply_to"]),
            ).fetchone()
            if not previous:
                raise ServiceError(409, "dataset_conversation_missing")
            payload = json.loads(previous["payload"])
            if payload.get("company_id") != row["company_id"]:
                raise ServiceError(409, "dataset_conversation_invalid")
            root = previous["request_pk"]
        group = hashlib.sha256(
            canonical([row["tenant_id"], row["subject_id"], root]).encode()
        ).hexdigest()
        bucket = int(group[:8], 16) % 10
        split = "test" if bucket == 0 else "dev" if bucket == 1 else "train"
        revision = hashlib.sha256(
            canonical(
                {
                    "content": content,
                    "source_revision": row["source_revision"],
                    "group": group,
                    "company": row["company_id"],
                }
            ).encode()
        ).hexdigest()
        return dict(row), content, revision, group, split

    def check_sources(self, db, ctx, entries):
        checked = {}
        for entry in entries:
            if entry["sample_id"] not in checked:
                checked[entry["sample_id"]] = self.source(db, ctx, entry["sample_id"])[
                    2
                ]
            if checked[entry["sample_id"]] != entry["source_revision"]:
                raise ServiceError(409, "dataset_source_changed")

    def owned(self, db, ctx, table, identity):
        require(ctx, "dataset_admin")
        key = {
            "dataset_exports": "export_id",
            "dataset_imports": "import_id",
            "dataset_releases": "release_id",
        }[table]
        row = db.execute(
            f"SELECT * FROM {table} WHERE {key}=%s AND tenant_id=%s AND subject_id=%s",
            (identity, ctx["tenant_id"], ctx["subject_id"]),
        ).fetchone()
        if not row:
            raise ServiceError(404, "not_found")
        if "expires_at" in row.keys() and row["expires_at"] <= time.time():
            raise ServiceError(410, "dataset_review_expired")
        return dict(row)

    def export(self, ctx, company_id, purpose, state, since, until, limit):
        require(ctx, "dataset_admin", company_id)
        export_id, entries, events = str(uuid4()), {}, []
        if self.registry:
            samples = self.registry.env(ctx, company_id)["datasets.sample"]
            rows = [(r["id"],) for r in samples.pages(
                [("review_state", "=", state), ("created_at", ">=", float(since)),
                 ("created_at", "<=", float(until))], maximum=limit + 1, order="created_at")]
        with self.store.connect() as db:
            if not self.registry:
                rows = db.execute(
                "SELECT sample_id FROM training_samples WHERE tenant_id=%s AND "
                "company_id=%s "
                "AND review_state=%s AND expires_at>%s AND created_at>=%s AND "
                "created_at<=%s "
                "ORDER BY created_at,sample_id LIMIT %s",
                (
                    ctx["tenant_id"],
                    company_id,
                    state,
                    time.time(),
                    since,
                    until,
                    limit + 1,
                ),
            ).fetchall()
            if len(rows) > limit:
                raise ServiceError(422, "dataset_export_limit_narrow_dates")
            for item in rows:
                row, content, revision, group, split = self.source(db, ctx, item[0])
                base = dict(
                    sample_id=row["sample_id"],
                    source_revision=revision,
                    group=group,
                    split=split,
                    company_id=company_id,
                    question=content["question"],
                    sale_order_id=content.get("sale_order_id"),
                )
                if purpose in ("router", "both"):
                    identity = row["sample_id"] + ":router"
                    entries[identity] = dict(
                        base,
                        entry_id=identity,
                        purpose="router",
                        question=question_with_context(base),
                        predicted_label=content.get("routing", {}).get(
                            "difficulty", ""
                        ),
                        correct_label="",
                        review_state="pending",
                        note="",
                    )
                if purpose in ("qwen", "both"):
                    steps = content.get("steps") or [{}]
                    for number, step in enumerate(steps):
                        identity = row["sample_id"] + ":qwen:" + str(number)
                        expected = step.get("expected", {})
                        entries[identity] = dict(
                            base,
                            entry_id=identity,
                            purpose="qwen",
                            roles=step.get("roles", []),
                            tool_names=step.get("tool_names", []),
                            observations=step.get("observations", []),
                            data_status="complete" if step else "missing_trajectory",
                            correct_action=expected.get("next_action", ""),
                            correct_tool=expected.get("tool") or "",
                            correct_arguments=canonical(expected.get("arguments", {})),
                            correct_answer=expected.get("answer") or "",
                            review_state="pending",
                            note="",
                        )
                trace_rows = db.execute(
                    "SELECT event_id,timestamp,span_id,parent_span_id,event,metadata "
                    "FROM trace_events WHERE request_pk=%s ORDER BY seq LIMIT 201",
                    (row["request_pk"],),
                ).fetchall()
                if len(trace_rows) > 200:
                    raise ServiceError(422, "dataset_trace_limit")
                events.extend(
                    [[row["sample_id"], *event.values()] for event in trace_rows]
                )
        if len(entries) > 2000 or len(events) > 10000:
            raise ServiceError(422, "dataset_export_limit")
        workbook = Workbook()
        workbook.remove(workbook.active)
        meta = workbook.create_sheet("Manifest")
        meta.append(["export_id", export_id])
        meta.append(["schema_version", "1"])
        for name, columns in COLUMNS.items():
            sheet = workbook.create_sheet(name)
            sheet.append(columns)
            for entry in entries.values():
                if entry["purpose"] != name.lower():
                    continue
                values = [entry.get(key, "") for key in columns]
                sheet.append(
                    [canonical(v) if isinstance(v, (dict, list)) else v for v in values]
                )
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for cells in sheet:
                for cell in cells:
                    cell.protection = Protection(
                        locked=columns[cell.column - 1] not in EDITABLE
                    )
                    if cell.row == 1:
                        cell.font = Font(bold=True)
            sheet.protection.sheet = True
            choices = {"review_state": '"pending,approved,rejected"'}
            if name == "Router":
                choices["correct_label"] = '"simple,hard,very_hard"'
            else:
                choices["correct_action"] = '"answer,ask,tool"'
            for key, formula in choices.items():
                validator = DataValidation(type="list", formula1=formula)
                sheet.add_data_validation(validator)
                letter = sheet.cell(1, columns.index(key) + 1).column_letter
                validator.add(f"{letter}2:{letter}{max(2, sheet.max_row)}")
        sheet = workbook.create_sheet("Audit")
        sheet.append(
            [
                "sample_id",
                "event_id",
                "timestamp",
                "span_id",
                "parent_span_id",
                "event",
                "metadata",
            ]
        )
        for event in events:
            sheet.append(event)
        guide = workbook.create_sheet("Guide")
        for line in [
            "Chỉ sửa các cột correct_*, review_state và note. Không thêm/xóa dòng.",
            "simple: CRUD, lọc, RAG rõ ràng. Qwen xử lý.",
            "hard: CRUD nhiều model; phân tích, so sánh, nhận xét, đánh giá. "
            "Codex một agent.",
            "very_hard: dự đoán; phân tích nhiều bên cần chia nhiệm vụ rồi tổng "
            "hợp. Codex A2A.",
            "Nhãn dự đoán không phải nhãn đúng. Chọn approved khi đã duyệt; "
            "rejected để loại.",
            "Qwen: arguments dùng JSON; answer/ask cần nội dung; tool không điền "
            "answer.",
            "missing_trajectory không được duyệt cho Qwen. Không suy diễn tool "
            "từ đáp án cuối.",
            "group và split cố định theo hội thoại; test không dùng cho train "
            "hoặc chọn cấu hình.",
            "File duyệt hết hạn sau 24 giờ; nguồn hết hạn/thu hồi thì không nhập "
            "hoặc tải được.",
            "Import không thực thi tool, không train, không deploy và không sửa "
            "audit gốc.",
        ]:
            guide.append([line])

        for sheet in workbook:
            for cells in sheet:
                for cell in cells:
                    if isinstance(cell.value, str):
                        if len(cell.value) > 32000 or ILLEGAL_CHARACTERS_RE.search(
                            cell.value
                        ):
                            raise ServiceError(422, "dataset_cell_not_representable")
                        cell.data_type = "s"
        output = io.BytesIO()
        workbook.save(output)
        if len(output.getvalue()) > self.store.settings.max_upload_bytes:
            raise ServiceError(413, "dataset_export_size_limit")
        with self.store.connect() as db:
            if (
                len(canonical(entries).encode()) > 10_000_000
                or db.execute(
                    "SELECT count(*) FROM dataset_exports WHERE tenant_id=%s "
                    "AND subject_id=%s AND expires_at>%s",
                    (ctx["tenant_id"], ctx["subject_id"], time.time()),
                ).fetchone()[0]
                >= 20
            ):
                raise ServiceError(429, "dataset_snapshot_capacity")
            db.execute(
                "INSERT INTO dataset_exports VALUES(%s,%s,%s,%s,%s,%s)",
                (
                    export_id,
                    ctx["tenant_id"],
                    ctx["subject_id"],
                    time.time(),
                    time.time() + 86400,
                    canonical(entries),
                ),
            )
            self.store.event(db, dict(ctx, stage="dataset_export"), "succeeded")
        return export_id, output.getvalue()

    def validate(self, ctx, data):
        require(ctx, "dataset_admin")
        if len(data) > self.store.settings.max_upload_bytes:
            raise ServiceError(413, "dataset_file_size_limit")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                files = archive.infolist()
                if len(files) > 100 or sum(f.file_size for f in files) > 20_000_000:
                    raise ValueError()
                if any(
                    "vbaproject" in f.filename.lower()
                    or "externallinks/" in f.filename.lower()
                    or f.flag_bits & 1
                    for f in files
                ):
                    raise ValueError()
            workbook = load_workbook(
                io.BytesIO(data), read_only=True, data_only=False, keep_links=False
            )
            if set(workbook.sheetnames) != {
                "Manifest",
                "Router",
                "Qwen",
                "Audit",
                "Guide",
            }:
                raise ValueError()
            export_id = workbook["Manifest"]["B1"].value
            if workbook["Manifest"]["B2"].value != "1":
                raise ValueError()
            for sheet in workbook:
                if sheet.max_row > 10001 or sheet.max_column > 20:
                    raise ValueError()
                for cells in sheet.iter_rows():
                    if any(c.data_type == "f" or c.data_type == "e" for c in cells):
                        raise ValueError()
        except Exception:
            raise ServiceError(422, "dataset_invalid_xlsx") from None
        with self.store.connect() as db:
            snapshot = self.owned(db, ctx, "dataset_exports", export_id)
            entries = json.loads(snapshot["content"])
            self.check_sources(db, ctx, entries.values())
        errors, reviewed, seen = [], [], set()
        for name, columns in COLUMNS.items():
            sheet = workbook[name]
            if [c.value for c in sheet[1]] != columns:
                errors.append(
                    dict(sheet=name, row=1, column="*", code="invalid_columns")
                )
                continue
            for number, cells in enumerate(sheet.iter_rows(min_row=2), 2):
                values = [
                    cell.value if cell.value is not None else "" for cell in cells
                ]
                entry = dict(zip(columns, values, strict=True))
                identity = entry["entry_id"]
                source = entries.get(identity) if isinstance(identity, str) else None
                code, column = None, "entry_id"
                if not source or source["purpose"] != name.lower() or identity in seen:
                    code = "unknown_or_duplicate_entry"
                else:
                    seen.add(identity)
                    for key in columns:
                        original = source.get(key, "")
                        original = (
                            canonical(original)
                            if isinstance(original, (list, dict))
                            else original
                        )
                        if key not in EDITABLE and entry[key] != original:
                            code, column = "immutable_cell_changed", key
                            break
                    try:
                        if code:
                            raise ValueError(code)
                        if any(
                            not isinstance(entry[k], str) or len(entry[k]) > 16000
                            for k in columns
                            if k in EDITABLE
                        ):
                            raise ValueError("invalid_text")
                        if entry["review_state"] not in {
                            "pending",
                            "approved",
                            "rejected",
                        }:
                            raise ValueError("invalid_review_state")
                        record = dict(
                            source,
                            **{k: redact(entry[k]) for k in columns if k in EDITABLE},
                        )
                        if entry["review_state"] == "approved":
                            if name == "Router":
                                column = "correct_label"
                                if entry["correct_label"] not in LABELS:
                                    raise ValueError("invalid_label")
                            else:
                                column = "correct_action"
                                if source["data_status"] != "complete":
                                    raise ValueError("missing_trajectory")
                                action = entry["correct_action"]
                                arguments = json.loads(
                                    record["correct_arguments"] or "{}"
                                )
                                expected = dict(
                                    next_action=action,
                                    tool=entry["correct_tool"] or None,
                                    arguments=arguments,
                                    answer=record["correct_answer"] or None,
                                )
                                decision = Decision.model_validate(expected)
                                if action not in {"tool", "answer", "ask"}:
                                    raise ValueError("invalid_action")
                                if action == "tool":
                                    column = "correct_tool"
                                    if (
                                        decision.tool not in source["tool_names"]
                                        or decision.tool not in DEFINITIONS
                                    ):
                                        raise ValueError("tool_not_available")
                                    model, role, _ = DEFINITIONS[decision.tool]
                                    if role not in source["roles"] or decision.answer:
                                        raise ValueError("tool_not_available")
                                    column = "correct_arguments"
                                    expected["arguments"] = model.model_validate(
                                        arguments
                                    ).model_dump()
                                elif decision.tool or arguments:
                                    raise ValueError("unexpected_tool_fields")
                                record["expected"] = expected
                        reviewed.append(record)
                    except (ValueError, TypeError, RecursionError, ValidationError):
                        code = code or "invalid_review_value"
                if code:
                    errors.append(
                        dict(sheet=name, row=number, column=column, code=code)
                    )
        workbook.close()
        if seen != set(entries):
            errors.append(
                dict(sheet="*", row=0, column="entry_id", code="missing_entries")
            )
        if errors:
            with self.store.connect() as db:
                self.store.event(
                    db, dict(ctx, stage="dataset_import_validate"), "rejected"
                )
            return {"valid": False, "errors": errors[:100], "error_count": len(errors)}
        identity = str(uuid4())
        with self.store.connect() as db:
            if (
                len(canonical(reviewed).encode()) > 10_000_000
                or db.execute(
                    "SELECT count(*) FROM dataset_imports WHERE tenant_id=%s "
                    "AND subject_id=%s AND expires_at>%s",
                    (ctx["tenant_id"], ctx["subject_id"], time.time()),
                ).fetchone()[0]
                >= 20
            ):
                raise ServiceError(429, "dataset_snapshot_capacity")
            db.execute(
                "INSERT INTO dataset_imports VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    identity,
                    export_id,
                    ctx["tenant_id"],
                    ctx["subject_id"],
                    time.time(),
                    min(snapshot["expires_at"], time.time() + 86400),
                    "validated",
                    hashlib.sha256(data).hexdigest(),
                    canonical(reviewed),
                ),
            )
            self.store.event(
                db, dict(ctx, stage="dataset_import_validate"), "succeeded"
            )
        return {
            "valid": True,
            "import_id": identity,
            "rows": len(reviewed),
            "approved": sum(r["review_state"] == "approved" for r in reviewed),
            "file_sha256": hashlib.sha256(data).hexdigest(),
            "errors": [],
        }

    def commit(self, ctx, identity):
        with self.store.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(19761201)")
            row = self.owned(db, ctx, "dataset_imports", identity)
            self.check_sources(db, ctx, json.loads(row["content"]))
            if row["state"] != "committed":
                db.execute(
                    "UPDATE dataset_imports SET state='committed' WHERE import_id=%s",
                    (identity,),
                )
                self.store.event(
                    db, dict(ctx, stage="dataset_import_commit"), "succeeded"
                )
        return {"import_id": identity, "state": "committed"}

    def release(self, ctx, identity, purpose):
        with self.store.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(19761201)")
            row = self.owned(db, ctx, "dataset_imports", identity)
            if row["state"] != "committed":
                raise ServiceError(409, "dataset_import_not_committed")
            entries = [
                r
                for r in json.loads(row["content"])
                if r["purpose"] == purpose and r["review_state"] == "approved"
            ]
            if not entries:
                raise ServiceError(422, "dataset_no_approved_rows")
            self.check_sources(db, ctx, entries)
            existing = db.execute(
                "SELECT release_id FROM dataset_releases WHERE import_id=%s AND "
                "purpose=%s",
                (identity, purpose),
            ).fetchone()
            if existing:
                return {"release_id": existing[0], "purpose": purpose}

            inputs = {}
            for entry in entries:
                fingerprint = canonical(
                    {
                        k: entry.get(k)
                        for k in (
                            ["question"]
                            if purpose == "router"
                            else [
                                "question",
                                "sale_order_id",
                                "roles",
                                "tool_names",
                                "observations",
                            ]
                        )
                    }
                )
                if fingerprint in inputs and inputs[fingerprint] != entry["group"]:
                    raise ServiceError(422, "dataset_duplicate_input_groups")
                inputs[fingerprint] = entry["group"]
            if (
                db.execute(
                    "SELECT count(*) FROM dataset_releases WHERE tenant_id=%s",
                    (ctx["tenant_id"],),
                ).fetchone()[0]
                >= 100
            ):
                raise ServiceError(429, "dataset_release_capacity")
            release_id = str(uuid4())
            content = dict(
                entries=entries,
                reviewed_by=ctx["subject_id"],
                reviewed_at=time.time(),
                schema_version=1,
                contract_sha256=serving_digest(self.store.settings),
            )
            db.execute(
                "INSERT INTO dataset_releases VALUES(%s,%s,%s,%s,%s,%s,%s)",
                (
                    release_id,
                    identity,
                    purpose,
                    ctx["tenant_id"],
                    ctx["subject_id"],
                    time.time(),
                    canonical(content),
                ),
            )
            self.store.event(db, dict(ctx, stage="dataset_release"), "succeeded")
        return {
            "release_id": release_id,
            "purpose": purpose,
            "counts": dict(Counter(r["split"] for r in entries)),
        }

    def download(self, ctx, identity, artifact=False):
        with self.store.connect() as db:
            row = self.owned(db, ctx, "dataset_releases", identity)
            content = json.loads(row["content"])
            entries = content["entries"]
            self.check_sources(db, ctx, entries)
        files, hashes = {}, {}
        for split in ("train", "dev", "test"):
            records = [r for r in entries if r["split"] == split]
            if row["purpose"] == "router":
                output = io.StringIO(newline="")
                writer = csv.DictWriter(
                    output, fieldnames=["question", "difficulty", "group"]
                )
                writer.writeheader()
                for record in records:
                    writer.writerow(
                        dict(
                            question=record["question"],
                            difficulty=record["correct_label"],
                            group=record["group"],
                        )
                    )
                files[split + ".csv"] = output.getvalue().encode()
            else:
                converted = [
                    dict(
                        id=r["entry_id"],
                        origin="reviewed",
                        split=split,
                        group=r["group"],
                        question=r["question"],
                        sale_order_id=r.get("sale_order_id"),
                        observations=r["observations"],
                        roles=r["roles"],
                        tool_names=r["tool_names"],
                        expected=r["expected"],
                        release_id=identity,
                        reviewed_by=content["reviewed_by"],
                        reviewed_at=content["reviewed_at"],
                    )
                    for r in records
                ]
                files[split + ".jsonl"] = "".join(
                    canonical(r) + "\n" for r in converted
                ).encode()
            hashes[split] = hashlib.sha256(
                files[split + (".csv" if row["purpose"] == "router" else ".jsonl")]
            ).hexdigest()
        manifest = dict(
            release_id=identity,
            purpose="qwen-tool-calling-only" if row["purpose"] == "qwen" else "router",
            source="reviewed",
            schema_version=1,
            production_approved=False,
            reviewed_by=content["reviewed_by"],
            reviewed_at=content["reviewed_at"],
            splits=dict(Counter(r["split"] for r in entries)),
            hashes=hashes,
            serving_prompt_sha256=content["contract_sha256"],
            real_eval=True,
            test_usage="held-out-only",
        )
        if not artifact:
            return manifest
        files["manifest.json"] = canonical(manifest).encode()
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in files.items():
                archive.writestr(
                    zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0)),
                    data,
                    compress_type=zipfile.ZIP_DEFLATED,
                )
        return output.getvalue()

    def cleanup(self):
        with self.store.connect() as db:
            now = time.time()
            db.execute("DELETE FROM dataset_exports WHERE expires_at<=%s", (now,))
            db.execute("DELETE FROM dataset_imports WHERE expires_at<=%s", (now,))
            rows = db.execute(
                "SELECT release_id,content FROM dataset_releases"
            ).fetchall()
            for row in rows:
                for entry in json.loads(row["content"])["entries"]:
                    source = db.execute(
                        "SELECT 1 FROM training_samples WHERE sample_id=%s "
                        "AND expires_at>%s "
                        "AND review_state!='rejected'",
                        (entry["sample_id"], now),
                    ).fetchone()
                    if not source:
                        db.execute(
                            "DELETE FROM dataset_releases WHERE release_id=%s",
                            (row["release_id"],),
                        )
                        break


def serving_digest(settings):
    root = Path(__file__).resolve().parents[3]
    digest = hashlib.sha256()
    for name in [
        "ceca_center/prompts/common.txt",
        "ceca_center/prompts/qwen.txt",
        "ceca_center/services/adapters/inference.py",
        "ceca_center/models/tool_schemas.py",
        "ceca_center/services/tools/tools.py",
    ]:
        source = (
            settings.prompts_dir / Path(name).name
            if "/prompts/" in name
            else root / name
        )
        digest.update(name.encode() + b"\x00" + source.read_bytes())
    return digest.hexdigest()
