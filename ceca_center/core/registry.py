"""Resolve trusted addon packages before importing any addon code."""

import ast
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from ceca_center import __version__
from ceca_center.config import option
from .discovery import PATHS, DiscoveryError, addon_paths, discover, mount


class Plan(dict):
    def __init__(self, paths):
        super().__init__()
        self.paths = paths
        self.versions = {}

    def mount_external(self):
        for package in {key.rpartition(".")[0] for key in self.values()}:
            if package.startswith("_ceca_ext_"):
                mount(package, self.paths[package])


def resolve(selection, paths=None):
    from ceca_center.core.lifecycle import version

    pin = option("CECA_CORE_VERSION", "")
    if pin and version(pin) != version(__version__):
        raise DiscoveryError(f"CECA_CORE_VERSION mismatch, running {__version__}")
    paths = addon_paths() if paths is None else paths
    packages = discover(paths)
    plan = Plan(paths)
    visiting = []
    versions = plan.versions

    def visit(name):
        if name in plan:
            return
        if name in visiting or name not in packages:
            reason = "cycle" if name in visiting else "missing"
            raise ValueError(f"Addon {reason}: {' -> '.join(visiting + [name])}")
        package, file = packages[name]
        manifest = ast.literal_eval(file.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or manifest.get("installable", True) is not True:
            raise ValueError(f"Invalid or unavailable addon: {file}")
        deps = manifest.get("depends", [])
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            raise ValueError(f"Invalid depends: {file}")
        visiting.append(name)
        for dep in deps:
            visit(dep)
        if "core_min" in manifest and version(__version__) < version(manifest["core_min"]):
            raise DiscoveryError(f"{name} requires core >= {manifest['core_min']}, running {__version__}")
        if "core_max_exclusive" in manifest and version(__version__) >= version(manifest["core_max_exclusive"]):
            raise DiscoveryError(f"{name} requires core < {manifest['core_max_exclusive']}, running {__version__}")
        minimum = manifest.get("depends_min", {})
        if not isinstance(minimum, dict) or not minimum.keys() <= set(deps):
            raise ValueError(f"Invalid depends_min: {name}")
        for dep, required in minimum.items():
            if version(versions[dep]) < version(required):
                raise DiscoveryError(f"{name} requires {dep} >= {required}, found {versions[dep]}")
        maximum = manifest.get("depends_max_exclusive", {})
        if not isinstance(maximum, dict) or not maximum.keys() <= set(deps):
            raise ValueError(f"Invalid depends_max_exclusive: {name}")
        for dep, bound in maximum.items():
            if version(versions[dep]) >= version(bound):
                raise DiscoveryError(f"{name} requires {dep} < {bound}, found {versions[dep]}")
        version(manifest.get("version"))
        versions[name] = manifest.get("version")
        visiting.pop()
        plan[name] = package

    for item in selection.split(","):
        if item.strip():
            visit(item.strip())
    return plan


class Registry:
    def __init__(self, plan):
        self.health_checks = {}
        self.overrides = {}
        self.models = {}
        self.plan = plan
        self.cleanups = []
        self.background = []
        self.lifespans = []
        self.services = {}
        self.jobs = {}
        self.job_roles = {}
        self.admissions = {}
        self.receipt_fields = {}
        self._owners = {}
        self._current = None
        self._depends = ()
        self.extensions = {}

    def model(self, model):
        from ceca_center.core.orm import Model

        if getattr(model, "_inherit", None):
            return self._extend_model(model)
        if not issubclass(model, Model) or model._name in self.models:
            raise ValueError(f"Invalid or duplicate model: {model}")
        if model._name.partition(".")[0] != self._current:
            raise ValueError(f"Model must belong to {self._current}")
        self.models[model._name] = (model, *model.setup(self.store))

    def _extend_model(self, extension):
        from psycopg import sql
        from ceca_center.core.orm import Model, Field, TYPES, SYSTEM
        import re

        name = extension._inherit
        if (not issubclass(extension, Model) or name not in self.models
                or name.partition(".")[0] not in self._depends):
            raise ValueError(f"Missing direct dependency for {name}")
        base, table, fields = self.models[name]
        if base._view or any(k.startswith("_") and not k.startswith("__") and k != "_inherit"
                             for k in vars(extension)):
            raise ValueError(f"Cannot override model policy or extend view: {name}")
        additions = extension.declarations()
        for key in vars(extension):
            if key in base.declarations() or key in SYSTEM or key in {"setup", "declarations", "env", "records"}:
                raise ValueError(f"Reserved or duplicate field: {key}")
        merged = type(base.__name__, (extension, base), {"_name": name})
        columns = dict(fields)
        with self.store.connect() as db:
            for key, field in additions.items():
                if not re.fullmatch("[a-z][a-z0-9_]{0,62}", key):
                    raise ValueError(key)
                if not isinstance(field, Field):
                    continue
                if field.required or field.kind not in TYPES:
                    raise ValueError(f"Extension fields must be nullable: {key}")
                signature = repr((TYPES[field.kind], field.groups, getattr(field, "target", None)))
                db.execute("INSERT INTO ai_field_owners VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                           (name, key, self._current, signature))
                owner = db.execute("SELECT addon,kind FROM ai_field_owners WHERE model=%s AND field=%s",
                                   (name, key)).fetchone()
                if (owner["addon"], owner["kind"]) != (self._current, signature):
                    raise ValueError(f"Incompatible extension column: {name}.{key}")
                db.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS {} {}").format(
                    sql.Identifier(table), sql.Identifier(key), sql.SQL(TYPES[field.kind])))
                columns[key] = field
        self.models[name] = (merged, table, columns)

    def env(self, ctx, workspace):
        from ceca_center.core.orm import Environment

        return Environment(self, self.store, self.identity, ctx["credential_digest"],
                           ctx["tenant_id"], ctx["subject_id"], workspace)

    def job(self, kind, handler, cleanup=None, *, role="service_user", admit=None,
            receipt_fields=("company_id", "kind")):
        if kind in self.jobs:
            raise ValueError(f"Duplicate job: {kind}")
        if admit is not None and not callable(admit):
            raise TypeError("Job admission must be callable")
        if (not isinstance(receipt_fields, tuple)
                or not all(isinstance(key, str) and key for key in receipt_fields)):
            raise TypeError("Receipt fields must be a tuple of field names")
        self.jobs[kind] = (handler, cleanup)
        self.job_roles[kind] = role
        self.receipt_fields[kind] = receipt_fields
        if admit is not None:
            self.admissions[kind] = admit

    def provide(self, key, value):
        if key in self.services:
            raise ValueError(f"Duplicate service: {key}")
        self.services[key] = value
        self._owners[key] = self._current

    def _check_dependency(self, key):
        owner = self._owners[key]
        if not self._current or (owner != self._current and owner not in self._depends):
            raise ValueError(f"{self._current} must depend on {owner} to use {key}")

    def service(self, key):
        self._check_dependency(key)
        return lambda *args, **kwargs: self.services[key](*args, **kwargs)

    def extend(self, key, wrapper):
        self._check_dependency(key)
        previous = self.services[key]
        if not callable(previous) or not callable(wrapper):
            raise TypeError(f"Expected callable extension for {key}")
        self.services[key] = partial(wrapper, previous)
        self.extensions.setdefault(key, []).append(self._current)

    def register_module(self, name, module, manifest, app):
        self._current = name
        self._depends = manifest.get("depends", ())
        try:
            module.register(app, self)
            if hasattr(module, "lifespan"):
                self.lifespans.append(module.lifespan)
        finally:
            self._current = None
            self._depends = ()

    def load(self, app):
        if isinstance(self.plan, Plan):
            self.plan.mount_external()
        from ceca_center.core.lifecycle import synchronize
        from ceca_center.core.parameters import Parameters
        from ceca_center.core.secrets import Secrets

        self.store = app.state.store
        self.store.admissions = self.admissions
        self.store.receipt_fields = self.receipt_fields
        self.config = Parameters(self.store)
        self.secrets = Secrets(self.store)
        self.identity = getattr(app.state, "registry", None)
        synchronize(self, app)

    @asynccontextmanager
    async def running(self, app):
        async with AsyncExitStack() as stack:
            for factory in self.lifespans:
                await stack.enter_async_context(factory(app))
            yield


