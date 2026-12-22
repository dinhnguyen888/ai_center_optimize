"""Relational fields and scoped recordsets."""
from dataclasses import dataclass
from hashlib import sha256

from psycopg import sql

from ceca_center.models.schemas import ServiceError


@dataclass(frozen=True)
class One2many:
    target: str
    inverse: str


@dataclass(frozen=True)
class Many2many:
    target: str


@dataclass(frozen=True)
class Computed:
    depends: tuple[str, ...]
    compute: object


def link_name(table, key):
    return sql.Identifier("link_" + sha256(f"{table}.{key}".encode()).hexdigest()[:32])


def finalize(registry, db):
    from ceca_center.core.orm import Many2one

    for model, table, fields in registry.models.values():
        for key, f in model.declarations().items():
            if isinstance(f, Computed):
                if not set(f.depends) <= fields.keys() or not callable(f.compute):
                    raise ValueError(f"Invalid compute: {key}")
            if not isinstance(f, (Many2one, One2many, Many2many)):
                continue
            target, related, columns = registry.models[f.target]
            if target._view or model._view:
                raise ValueError("Relations require stored models")
            if isinstance(f, One2many):
                inverse = columns.get(f.inverse)
                if not isinstance(inverse, Many2one) or inverse.target != model._name:
                    raise ValueError(f"Invalid inverse: {key}")
            elif isinstance(f, Many2many):
                db.execute(sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                    src TEXT REFERENCES {}(id) ON DELETE CASCADE,
                    dst TEXT REFERENCES {}(id) ON DELETE CASCADE,
                    PRIMARY KEY(src,dst))""").format(
                        link_name(table, key), sql.Identifier(table), sql.Identifier(related)))
            else:
                constraint = "ref_" + sha256(f"{table}.{key}".encode()).hexdigest()[:32]
                if not db.execute("SELECT 1 FROM pg_constraint WHERE conrelid=to_regclass(%s) AND conname=%s",
                                  (table, constraint)).fetchone():
                    db.execute(sql.SQL("ALTER TABLE {} ADD CONSTRAINT {} FOREIGN KEY ({}) REFERENCES {}(id)").format(
                        sql.Identifier(table), sql.Identifier(constraint), sql.Identifier(key), sql.Identifier(related)))


class Recordset:
    def __init__(self, records, ids):
        self.records = records
        self.ids = tuple(dict.fromkeys([ids] if isinstance(ids, str) else ids))
        if len(self.ids) > 100 or not all(isinstance(i, str) for i in self.ids):
            raise ServiceError(422, "invalid_recordset")

    def read(self):
        if not self.ids:
            return []
        rows = self.records.search([("id", "in", self.ids)], limit=100)
        index = {row["id"]: row for row in rows}
        if len(index) != len(self.ids):
            raise ServiceError(404, "not_found")
        return [index[i] for i in self.ids]

    def mapped(self, key):
        return [row[key] for row in self.read()]

    def filtered(self, predicate):
        return Recordset(self.records, [r["id"] for r in self.read() if predicate(r)])

    def write(self, values):
        with self.records.env.store.atomic():
            for key in self.ids:
                self.records.write(key, values)

    def unlink(self):
        with self.records.env.store.atomic():
            for key in self.ids:
                self.records.unlink(key)


class Relations:
    def browse(self, ids):
        return Recordset(self, ids)

    def related(self, record_id, key):
        from ceca_center.core.orm import Many2one

        row = self.read(record_id)
        field = getattr(self.model, key, None)
        if not isinstance(field, (One2many, Many2many, Many2one)):
            raise ServiceError(422, "invalid_relation")
        target = self.env[field.target]
        if isinstance(field, Many2one):
            if key not in row:
                raise ServiceError(403, "field_forbidden")
            return target.browse([row[key]] if row[key] else [])
        if isinstance(field, One2many):
            rows = target.search({field.inverse: record_id}, limit=100)
        else:
            link = link_name(self.table_name, key)
            with self.env.store.connect() as db:
                ids = [r[0] for r in db.execute(
                    sql.SQL("SELECT dst FROM {} WHERE src=%s").format(link), (record_id,))]
            rows = target.search([("id", "in", ids)], limit=100)
        return target.browse([r["id"] for r in rows])

    def set_links(self, record_id, key, ids):
        field = getattr(self.model, key, None)
        if not isinstance(field, Many2many) or not isinstance(ids, (list, tuple)):
            raise ServiceError(422, "invalid_relation")
        link = link_name(self.table_name, key)
        with self.env.store.atomic() as db:
            scope, _ = self._access("write")
            self._check_rules(db, "write", record_id)
            scope["id"] = record_id
            if not db.execute(sql.SQL("SELECT 1 FROM {} WHERE {} FOR UPDATE").format(
                    self.table, self._where(scope)), tuple(scope.values())).fetchone():
                raise ServiceError(404, "not_found")
            targets = self.env[field.target].browse(ids)
            targets.read()
            db.execute(sql.SQL("DELETE FROM {} WHERE src=%s").format(link), (record_id,))
            for dst in targets.ids:
                db.execute(sql.SQL("INSERT INTO {} VALUES(%s,%s)").format(link), (record_id, dst))
        self.env.invalidate_all()

