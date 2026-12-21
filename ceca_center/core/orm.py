"""Scoped PostgreSQL models for trusted addons. No client supplied SQL or sudo."""

import re
from dataclasses import dataclass, field as attribute
from uuid import uuid4

from psycopg import sql
from psycopg.errors import ForeignKeyViolation

from ceca_center.models.schemas import ServiceError
from ceca_center.core.relations import Computed, Many2many, One2many, Relations

OPS = {"create", "read", "write", "unlink"}
TYPES = {str: "TEXT", int: "BIGINT", bool: "BOOLEAN", float: "DOUBLE PRECISION"}
SYSTEM = {"id", "tenant_id", "workspace_id", "owner_id"}


@dataclass(frozen=True)
class Domain:
    key: str
    operator: str
    value: object

    def __and__(self, other):
        return _Branch(self, "AND", other)

    def __or__(self, other):
        return _Branch(self, "OR", other)

    def __invert__(self):
        return _Branch(self, "NOT", None)


class _Branch(Domain):
    pass


@dataclass(frozen=True)
class Field:
    kind: type = str
    required: bool = False
    groups: tuple[str, ...] = ()


class Many2one(Field):
    def __init__(self, target, *, required=False, groups=()):
        super().__init__(str, required, groups)
        object.__setattr__(self, "target", target)


class Model:
    def __init__(self, records):
        self.records = records
        self.env = records.env

    @classmethod
    def declarations(cls):
        return {key: value for base in reversed(cls.__mro__) for key, value in vars(base).items()
                if isinstance(value, (Field, Computed, Many2many, One2many))}

    _view = None
    _mutable_view = False
    _grant_roles = False

    @staticmethod
    def _allow_row(env, row):
        return True
    _acl = {}  # role -> operations
    _workspace_rules = {}  # role -> operations allowed on other owners' rows

    @classmethod
    def setup(cls, store):
        name = cls._name
        if not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+", name):
            raise ValueError(f"Invalid model name: {name}")
        if "__" in name or "_." in name:
            raise ValueError(name)
        table = "addon_" + name.replace(".", "__")
        if len(table) > 63:
            raise ValueError(name)
        for rules in (cls._acl, cls._workspace_rules):
            if any(isinstance(ops, str) or set(ops) - OPS for ops in rules.values()):
                raise ValueError(f"Invalid operations for {name}")
        fields = {k: v for k, v in cls.declarations().items() if isinstance(v, Field)}
        if not fields or SYSTEM.intersection(fields):
            raise ValueError(f"Invalid fields for {name}")
        columns = []
        for key, field in fields.items():
            if not re.fullmatch("[a-z][a-z0-9_]{0,62}", key) or field.kind not in TYPES:
                raise ValueError(key)
            columns.append(sql.SQL("{} {} {}").format(
                sql.Identifier(key), sql.SQL(TYPES[field.kind]),
                sql.SQL("NOT NULL" if field.required else "")))
        with store.connect() as db:
            if cls._view:
                if not cls._mutable_view and any(set(ops) - {"read"} for ops in cls._acl.values()):
                    raise ValueError("Views must be read-only")
                db.execute(sql.SQL("CREATE OR REPLACE VIEW {} AS ").format(sql.Identifier(table))
                           + sql.SQL(cls._view))
                return table, fields
            db.execute(sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
                owner_id TEXT NOT NULL, {})""").format(
                sql.Identifier(table), sql.SQL(", ").join(columns)))
            db.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (tenant_id,workspace_id,owner_id)")
                       .format(sql.Identifier("scope_" + table[6:]), sql.Identifier(table)))
        return table, fields


@dataclass(frozen=True)
class Environment:
    registry: object
    store: object
    identity: object
    digest: str = attribute(repr=False)
    tenant: str
    subject: str
    workspace: str
    _cache: dict = attribute(default_factory=dict, repr=False, compare=False)

    def invalidate_all(self):
        self._cache.clear()

    def current(self):
        ctx = self.identity.resolve(self.digest)
        if (ctx["tenant_id"] != self.tenant or ctx["subject_id"] != self.subject
                or self.workspace not in ctx["allowed_company_ids"]):
            raise ServiceError(403, "access_revoked")
        return ctx

    def __getitem__(self, name):
        return Records(self, *self.registry.models[name])


class Records(Relations):
    @property
    def methods(self):
        return self.model(self)

    def __init__(self, env, model, table, fields):
        self.env, self.model = env, model
        self.table_name = table
        self.table, self.fields = sql.Identifier(table), fields

    def _access(self, operation):
        ctx = self.env.current()
        roles = {r for r in ctx["role_ids"] if operation in self.model._acl.get(r, ())}
        if not roles:
            raise ServiceError(403, "forbidden")
        scope = {"tenant_id": self.env.tenant, "workspace_id": self.env.workspace}
        if operation == "create" or not any(
            operation in self.model._workspace_rules.get(r, ()) for r in roles
        ):
            scope["owner_id"] = self.env.subject
        visible = {k for k, f in self.fields.items()
                   if not f.groups or set(f.groups).intersection(ctx["role_ids"])}
        return scope, visible

    def _validate(self, values, allowed, create=False):
        if not isinstance(values, dict) or values.keys() - allowed:
            raise ServiceError(403, "field_forbidden")
        for key, field in self.fields.items():
            if key not in values and not create:
                continue
            value = values.get(key)
            if value is None and not field.required:
                continue
            if type(value) is not field.kind or (
                field.kind is int and not -(2**63) <= value < 2**63
            ):
                raise ServiceError(422, "invalid_field")

    @staticmethod
    def _where(filters):
        return sql.SQL(" AND ").join(
            sql.SQL("{} IS NOT DISTINCT FROM %s").format(sql.Identifier(k)) for k in filters
        )

    def create(self, values):
        scope, allowed = self._access("create")
        if hasattr(self.model, "_prepare_create"):
            with self.env.store.atomic() as db:
                values = self.model._prepare_create(self.env, db, values)
                return self._insert(scope, allowed, values)
        return self._insert(scope, allowed, values)

    def _insert(self, scope, allowed, values):
        self._validate(values, allowed, True)
        row = dict(scope, id=str(uuid4()), **values)
        query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            self.table, sql.SQL(",").join(map(sql.Identifier, row)),
            sql.SQL(",").join(sql.Placeholder() for _ in row))
        with self.env.store.atomic() as db:
            self._check_links(values)
            db.execute(query, tuple(row.values()))
        self.env.invalidate_all()
        return row["id"]

    def _check_links(self, values):
        for key, value in values.items():
            field = self.fields[key]
            if isinstance(field, Many2one) and value is not None:
                self.env[field.target].read(value)

    def _domain(self, domain, allowed, budget=None):
        if budget is None:
            budget = [100]
        budget[0] -= 1
        if budget[0] < 0:
            raise ServiceError(422, "domain_too_large")
        if isinstance(domain, _Branch):
            if not isinstance(domain.key, Domain):
                raise ServiceError(422, "invalid_domain")
            left, values = self._domain(domain.key, allowed, budget)
            if domain.operator == "NOT":
                return [sql.SQL("(NOT {})").format(left[0])], values
            if not isinstance(domain.value, Domain) or domain.operator not in ("AND", "OR"):
                raise ServiceError(422, "invalid_domain")
            right, params = self._domain(domain.value, allowed, budget)
            return [sql.SQL("({} {} {})").format(left[0], sql.SQL(domain.operator), right[0])], values + params
        if isinstance(domain, Domain):
            domain = [(domain.key, domain.operator, domain.value)]
        if isinstance(domain, dict):
            domain = [(k, "=", v) for k, v in domain.items()]
        if not isinstance(domain, (list, tuple)) or len(domain) > 50:
            raise ServiceError(422, "invalid_domain")
        clauses, params = [], []
        operators = {"=": "IS NOT DISTINCT FROM", "!=": "IS DISTINCT FROM",
                     ">": ">", ">=": ">=", "<": "<", "<=": "<=", "ilike": "ILIKE"}
        for term in domain:
            if not isinstance(term, (tuple, list)) or len(term) != 3:
                raise ServiceError(422, "invalid_domain")
            key, op, value = term
            if not isinstance(key, str) or key not in allowed | {"id"}:
                raise ServiceError(403, "field_forbidden")
            kind = str if key == "id" else self.fields[key].kind
            if op == "in" and isinstance(value, (list, tuple)) and len(value) <= 100:
                values = list(value)
                clause = sql.SQL("{} = ANY(%s)").format(sql.Identifier(key))
                params.append(values)
            elif isinstance(op, str) and op in operators and (op != "ilike" or kind is str):
                values = [value]
                clause = sql.SQL("{} {} %s").format(sql.Identifier(key), sql.SQL(operators[op]))
                params.append(value)
            else:
                raise ServiceError(422, "invalid_domain")
            if any(type(v) is not kind and not (v is None and op in ("=", "!=")) for v in values):
                raise ServiceError(422, "invalid_domain")
            if isinstance(self.fields.get(key), Many2one):
                for target_id in values:
                    if target_id is not None:
                        self.env[self.fields[key].target]._check_visible(target_id)
            clauses.append(clause)
        return clauses, params

    def pages(self, filters=None, *, maximum=None, order="id"):
        offset = 0
        while maximum is None or offset < maximum:
            size = 100 if maximum is None else min(100, maximum - offset)
            rows, count = self._page(filters, size, order, False, offset)
            yield from rows
            if count < size:
                break
            offset += size

    def search(self, filters=None, limit=50, *, order="id", descending=False, offset=0):
        return self._page(filters, limit, order, descending, offset)[0]

    def _page(self, filters, limit, order, descending, offset):
        scope, allowed = self._access("read")
        if (type(limit) is not int or not 1 <= limit <= 100 or order not in allowed | {"id"}
                or type(offset) is not int or offset < 0):
            raise ServiceError(422, "invalid_search")
        clauses, params = self._domain([] if filters is None else filters, allowed)
        if self.model._grant_roles:
            clauses.append(sql.SQL("grant_roles && %s::text[]"))
            params.append(list(self.env.current()["role_ids"]))
        where = sql.SQL(" AND ").join([self._where(scope), *clauses])
        query = sql.SQL("SELECT {} FROM {} WHERE {} ORDER BY {} {}, id LIMIT %s OFFSET %s").format(
            sql.SQL(",").join(map(sql.Identifier, ["id", *sorted(allowed)])),
            self.table, where, sql.Identifier(order), sql.SQL("DESC" if descending else "ASC"))
        with self.env.store.connect() as db:
            rows = [dict(row) for row in db.execute(query, (*scope.values(), *params, limit, offset))]
        for row in rows:
            for key in allowed:
                field = self.fields[key]
                if isinstance(field, Many2one) and row[key] is not None:
                    try:
                        self.env[field.target]._check_visible(row[key])
                    except ServiceError as error:
                        if error.status not in (403, 404):
                            raise
                        row[key] = None
            for key, field in self.model.declarations().items():
                if isinstance(field, Computed) and set(field.depends) <= allowed:
                    args = tuple(row[k] for k in field.depends)
                    token = (self.model._name, key, row["id"], args)
                    if token not in self.env._cache:
                        self.env._cache[token] = field.compute(*args)
                    row[key] = self.env._cache[token]
        return [row for row in rows if self.model._allow_row(self.env, row)], len(rows)

    def _check_visible(self, record_id):
        scope, _ = self._access("read")
        scope["id"] = record_id
        with self.env.store.connect() as db:
            if not db.execute(sql.SQL("SELECT 1 FROM {} WHERE {}").format(
                    self.table, self._where(scope)), tuple(scope.values())).fetchone():
                raise ServiceError(404, "not_found")

    def read(self, record_id):
        rows = self.search({"id": record_id}, 1)
        if not rows:
            raise ServiceError(404, "not_found")
        return rows[0]

    def write(self, record_id, values):
        return self._change(record_id, "write", values)

    def unlink(self, record_id):
        try:
            return self._change(record_id, "unlink", {})
        except ForeignKeyViolation:
            raise ServiceError(409, "record_in_use") from None

    def _change(self, record_id, operation, values):
        scope, allowed = self._access(operation)
        if not isinstance(record_id, str):
            raise ServiceError(422, "invalid_record_id")
        scope["id"] = record_id
        self._validate(values, allowed)
        if operation == "write":
            if not values:
                raise ServiceError(422, "empty_update")
            assignments = sql.SQL(",").join(
                sql.SQL("{}=%s").format(sql.Identifier(k)) for k in values)
            query = sql.SQL("UPDATE {} SET {} WHERE {}").format(
                self.table, assignments, self._where(scope))
        else:
            query = sql.SQL("DELETE FROM {} WHERE {}").format(self.table, self._where(scope))
        with self.env.store.atomic() as db:
            self._check_links(values)
            if operation == "unlink" and hasattr(self.model, "_before_unlink"):
                self.model._before_unlink(self.env, db, record_id)
            if not db.execute(query, (*values.values(), *scope.values())).rowcount:
                raise ServiceError(404, "not_found")
        self.env.invalidate_all()
        return True
