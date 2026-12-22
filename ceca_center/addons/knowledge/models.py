from ceca_center import orm


class RequestSource(orm.Model):
    _name = "knowledge.request_source"
    _acl = {"service_user": {"read"}}
    _view = """SELECT request_pk || ':' || document_id || ':' || version_id || ':' || location AS id,
        r.tenant_id, r.payload::jsonb ->> 'company_id' AS workspace_id, r.subject_id AS owner_id,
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
