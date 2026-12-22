import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter
from pydantic import Field

from . import documents as document_routes, requests
from ceca_center.routes.common import Input, NewConversation
from ceca_center.core.orchestration.worker import check_resources
from ceca_center.addons.knowledge.rag.documents import Documents
from ceca_center.addons.knowledge.rag.uploads import Uploads
from ceca_center.auth import require
from ceca_center.routes.common import authenticated
from ceca_center import orm


class Provenance(orm.Model):
    _name = "knowledge.provenance"
    _acl = {"service_user": {"read"}}
    _workspace_rules = {"service_user": {"read"}}
    _view = """SELECT document_id AS id, tenant_id, tenant_id AS workspace_id,
        tenant_id AS owner_id, document_id, source, license FROM knowledge_provenance"""
    document_id = orm.Field()
    source = orm.Field(required=True)
    license = orm.Field(required=False)


class ProvenanceWrite(orm.Model):
    _name = "knowledge.provenance_write"
    _acl = _workspace_rules = {"document_admin": {"create"}}
    document_id = orm.Field(required=True)
    source = orm.Field(required=True)
    license = orm.Field(required=False)

    @classmethod
    def _prepare_create(cls, env, db, values):
        values = dict(values)
        document_id = values.pop("document_id")
        db.execute(
            "INSERT INTO knowledge_provenance VALUES(%s,%s,%s,%s) "
            "ON CONFLICT(document_id) DO NOTHING",
            (document_id, env.tenant, values["source"], values["license"]),
        )
        values["id"] = document_id
        values["document_id"] = document_id
        return values


class RequestSource(orm.Model):
    _name = "knowledge.request_source"
    _acl = _workspace_rules = {"service_user": {"read"}}
    _view = """SELECT request_pk || ':' || document_id || ':' || version_id || ':' || location AS id,
        r.tenant_id, 'default' AS workspace_id, r.subject_id AS owner_id,
        s.request_pk, s.document_id, s.version_id, s.location
        FROM request_sources s JOIN requests r USING (request_pk)"""
    request_pk = orm.Field(required=True)
    document_id = orm.Field(required=True)
    version_id = orm.Field(required=True)
    location = orm.Field(required=True)


class Document(orm.Model):
    _name = "knowledge.document"
    _acl = _workspace_rules = {"service_user": {"read"}}
    _grant_roles = True
    _view = """SELECT d.document_id AS id,d.tenant_id,d.owner AS owner_id,
        g.company_id AS workspace_id, d.display_name,d.status,d.current_version_id,
        p.source,p.license,array_agg(g.role_id) AS grant_roles
        FROM knowledge_documents d JOIN access_grants g
          ON g.document_id=d.document_id AND g.tenant_id=d.tenant_id
        LEFT JOIN knowledge_provenance p ON p.document_id=d.document_id AND p.tenant_id=d.tenant_id
        WHERE d.status='active'
        GROUP BY d.document_id,g.company_id,p.source,p.license"""
    display_name = orm.Field()
    status = orm.Field()
    current_version_id = orm.Field()
    source = orm.Field()
    license = orm.Field()


class Query(Input):
    question: str = Field(min_length=1, max_length=12000)


class KnowledgeInput(NewConversation):
    title: str = Field(min_length=1, max_length=200)
    markdown: str = Field(min_length=1, max_length=48000)
    source: str = Field(min_length=1, max_length=1000)
    license: str = Field(min_length=1, max_length=200)
    request_id: UUID = Field(default_factory=uuid4)


def register(app, registry):
    routes = APIRouter(tags=["knowledge"])
    store = app.state.store
    with store.connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS knowledge_provenance(
                document_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
                source TEXT NOT NULL, license TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS request_sources (
                request_pk TEXT NOT NULL REFERENCES requests(request_pk) ON DELETE CASCADE,
                document_id TEXT NOT NULL, version_id TEXT NOT NULL, location TEXT NOT NULL,
                PRIMARY KEY(request_pk,document_id,version_id,location));
        """)
    uploads = Uploads(store)
    settings, engine = registry.service("ai_base.provider")("knowledge")
    registry.health_checks["retrieval"] = lambda: "hybrid" if settings.qdrant_url else "lexical"
    documents = Documents(store, uploads, engine)
    app.state.uploads = uploads
    app.state.documents = documents
    registry.model(Provenance)
    registry.model(ProvenanceWrite)
    registry.model(RequestSource)
    app.state.knowledge_sources = lambda ctx, workspace, request_pk: bool(
        registry.env(ctx, workspace)["knowledge.request_source"].search(
            [("request_pk", "=", request_pk)], limit=1
        )
    )
    registry.provide("knowledge.citations_allowed", documents.citations_allowed)

    def retrieve(env, args):
        return documents.retrieve(env.current(), env.workspace, args.question)

    registry.ai.add("rag", "knowledge.lexical", Query, retrieve, role="service_user")
    registry.cleanups.extend([uploads.cleanup, documents.cleanup])

    def ingest(job, payload, ctx):
        store.stage(job, "document_ingestion")
        return documents.ingest(job, payload, ctx)

    def consume(job):
        upload_id = json.loads(job["payload"]).get("upload_id")
        if upload_id:
            uploads.consume(upload_id)

    registry.job("ingest", ingest, consume, role="document_admin", admit=uploads.reserve,
                 receipt_fields=("company_id", "kind", "upload_id"))
    registry.model(Document)
    app.include_router(requests.build_router(app))
    app.include_router(document_routes.build_router(app))

    @routes.post("/api/v1/knowledge", status_code=202)
    def knowledge(body: KnowledgeInput, ctx=authenticated):
        require(ctx, "document_admin", body.workspace_id)
        app.state.audit.guard()
        check_resources(app.state.settings)
        # Store source/license alongside the document; never fetch user-supplied URLs.
        reference = (
            datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + str(body.request_id)
        )
        upload = app.state.uploads.create(
            ctx, body.workspace_id, body.markdown.encode(), "document.md"
        )
        try:
            payload = documents.ingest_payload(
                ctx,
                {
                    "request_id": reference,
                    "company_id": body.workspace_id,
                    "upload_id": upload["upload_id"],
                    "title": body.title,
                    "grants": [
                        {"company_id": body.workspace_id, "role_id": "service_user"}
                    ],
                },
            )
            with store.atomic():
                row = store.admit(ctx, payload, ctx["credential_digest"])
                registry.env(ctx, body.workspace_id)["knowledge.provenance_write"].create(
                    {"document_id": payload["document_id"],
                     "source": body.source, "license": body.license}
                )
            return {
                "document_id": payload["document_id"],
                "request_id": reference,
                "state": row["state"],
            }
        except BaseException:
            app.state.uploads.consume(upload["upload_id"])
            raise

    @routes.get("/api/v1/knowledge")
    def list_knowledge(workspace_id: str = "default", ctx=authenticated):
        require(ctx, "service_user", workspace_id)
        model = registry.env(ctx, workspace_id)["knowledge.document"]
        items = list(model.pages())
        for item in items:
            item["document_id"] = item.pop("id")
        return {"items": items}

    app.include_router(routes)
