"""Each step commits its ORM effects and checkpoint in the same transaction."""

import asyncio
import hashlib
import inspect
import json
import time
from dataclasses import dataclass
from uuid import UUID, uuid4, uuid5

from psycopg.errors import QueryCanceled
from pydantic import BaseModel, ValidationError

from ceca_center.addons.ai_base.routing import run_budget
from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError

from . import persistence as queries


@dataclass(frozen=True)
class Approval:
    next_step: str
    role: str = "workflow_approver"


@dataclass(frozen=True)
class External:
    """A trusted async adapter or a registered agent name, never supplied by run data."""

    handler: object
    inputs: tuple
    output: str
    next_step: str | None = None
    result_schema: type[BaseModel] | None = None
    map_inputs: object = None

    def arguments(self, data):
        values = {key: data[key] for key in self.inputs}
        return self.map_inputs(values) if self.map_inputs else values


@dataclass(frozen=True)
class Flow:
    name: str
    version: str
    schema: type[BaseModel]
    steps: dict
    role: str = "service_user"
    attempts: int = 3
    timeout: int = 30
    max_steps: int = 100
    max_tokens: int = 0
    max_microusd: int = 0


def encode(data):
    value = json.dumps(data, allow_nan=False, ensure_ascii=False)
    if not isinstance(data, dict) or len(value.encode()) > 65536:
        raise ServiceError(422, "invalid_workflow_data")
    return value


class Engine:
    def __init__(self, registry):
        self.registry = registry
        self.store = registry.store
        self.flows = {}
        with self.store.connect() as db:
            queries.initialize(db)

    def add(self, flow):
        if (
            not flow.name
            or not flow.version
            or flow.name in self.flows
            or "start" not in flow.steps
            or not issubclass(flow.schema, BaseModel)
            or not 1 <= flow.attempts <= 10
            or not 1 <= flow.timeout <= 600
            or not 1 <= flow.max_steps <= 100
            or any(type(n) is not int or n < 0 for n in (flow.max_tokens, flow.max_microusd))
        ):
            raise ValueError("invalid workflow definition")
        for name, step in flow.steps.items():
            if isinstance(step, External):
                if (
                    not name
                    or not step.output
                    or not isinstance(step.inputs, tuple)
                    or (
                        step.map_inputs is not None
                        and (
                            not callable(step.map_inputs)
                            or inspect.iscoroutinefunction(step.map_inputs)
                        )
                    )
                    or (
                        step.result_schema is not None
                        and not issubclass(step.result_schema, BaseModel)
                    )
                    or (step.next_step is not None and step.next_step not in flow.steps)
                    or not (
                        inspect.iscoroutinefunction(step.handler)
                        or isinstance(step.handler, str)
                        and ("agent", step.handler) in self.registry.ai.entries
                    )
                ):
                    raise ValueError("invalid external step")
                continue
            if not name or (isinstance(step, Approval) and step.next_step not in flow.steps):
                raise ValueError("invalid workflow transition")
            if not isinstance(step, Approval) and (
                not callable(step) or inspect.iscoroutinefunction(step)
            ):
                raise ValueError("expected synchronous workflow step")
        self.flows[flow.name] = flow

    def audit(self, db, env, key, state):
        self.store.event(
            db,
            dict(
                tenant_id=env.tenant,
                subject_id=env.subject,
                stage="workflow",
                sanitized_record_refs=[key],
                payload=json.dumps({"company_id": env.workspace}),
            ),
            state,
        )

    def start(self, env, name, data, request_id=None):
        flow = self.flows.get(name)
        if not flow:
            raise ServiceError(404, "unknown_flow")
        require(env.current(), flow.role, env.workspace)
        try:
            value = flow.schema.model_validate(data, strict=True, extra="forbid")
        except ValidationError:
            raise ServiceError(422, "invalid_workflow_input") from None
        key = str(uuid4())
        payload = value.model_dump(mode="json")
        encoded = encode(payload)
        with self.store.connect() as db:
            if request_id is not None:
                if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
                    raise ServiceError(422, "invalid_request_id")
                scope = (env.tenant, env.workspace, env.subject, request_id)
                fingerprint = hashlib.sha256(
                    json.dumps([name, flow.version, payload], sort_keys=True).encode()
                ).hexdigest()
                inserted = queries.reserve_key(db, scope, fingerprint, key)
                if not inserted.rowcount:
                    old = queries.previous_run(db, scope)
                    if old["fingerprint"] != fingerprint:
                        raise ServiceError(409, "request_id_conflict")
                    return old["run_id"]
            queries.create_run(
                db,
                key=key,
                tenant=env.tenant,
                workspace=env.workspace,
                subject=env.subject,
                credential=env.digest,
                name=name,
                version=flow.version,
                data=encoded,
                now=time.time(),
            )
            self.audit(db, env, key, "queued")
        return key

    def definition(self, row):
        flow = self.flows.get(row["flow"])
        if not flow or flow.version != row["version"]:
            raise ServiceError(409, "flow_version_mismatch")
        return flow

    def search(self, env, term, state, limit, offset):
        require(env.current(), "service_user", env.workspace)
        if not 1 <= limit <= 100 or offset < 0:
            raise ServiceError(422, "invalid_search")
        pattern = f"%{term}%"
        with self.store.connect() as db:
            return queries.search(
                db,
                tenant=env.tenant,
                workspace=env.workspace,
                subject=env.subject,
                state=state,
                pattern=pattern,
                limit=limit,
                offset=offset,
            )

    def manage(self, env, key=None, action="show", expected_step=None, result=None):
        ctx = env.current()
        with self.store.atomic() as db:
            scope = (env.tenant, env.workspace)
            if not key and action == "show":
                return queries.recent(db, scope, env.subject)
            row = queries.lock_run(db, scope, key)
            if not row:
                raise ServiceError(404, "run_not_found")
            flow = self.definition(row)
            step = flow.steps[row["step"]]
            owner = env.subject == row["owner_id"]
            waiting = row["state"] == "waiting" and isinstance(step, Approval)
            if not owner and not waiting:
                raise ServiceError(404, "run_not_found")
            require(ctx, flow.role if owner else step.role, env.workspace)
            if action == "show":
                return {
                    k: row[k]
                    for k in (
                        "id",
                        "flow",
                        "version",
                        "step",
                        "state",
                        "data",
                        "attempts",
                        "error",
                        "transitions",
                        "operation_id",
                    )
                }
            if (
                action == "reconcile"
                and owner
                and row["state"] == "uncertain"
                and isinstance(step, External)
                and row["transitions"] == expected_step
            ):
                require(ctx, "workflow_reconcile", env.workspace)
                self.complete(db, row, step, result)
            elif action == "retry" and owner and row["state"] == "failed":
                queries.retry(db, time.time(), env.digest, key)
            elif (
                action in ("approve", "reject")
                and waiting
                and not owner
                and expected_step == row["transitions"]
            ):
                queries.decide(
                    db,
                    "queued" if action == "approve" else "rejected",
                    step.next_step if action == "approve" else row["step"],
                    time.time(),
                    key,
                )
            else:
                raise ServiceError(409, "invalid_transition")
            self.audit(db, env, key, action)
            return {"id": key, "action": action}

    def claim(self):
        now = time.time()
        with self.store.atomic() as db:
            queries.expire_dispatch(db, now)
            row = queries.next_run(db, now)
            if not row:
                return
            flow = self.flows.get(row["flow"])
            lease = str(uuid4())
            queries.claim(db, lease, now + (flow.timeout if flow else 30), row["id"])
            return row["id"], lease

    def complete(self, db, row, step, result):
        if step.result_schema:
            try:
                result = step.result_schema.model_validate(result, strict=True).model_dump(
                    mode="json"
                )
            except ValidationError:
                raise ServiceError(422, "invalid_step_result") from None
        data = dict(row["data"], **{step.output: result})
        queries.complete(
            db,
            state="queued" if step.next_step else "succeeded",
            data=encode(data),
            step=step.next_step or row["step"],
            now=time.time(),
            key=row["id"],
        )

    async def invoke(self, env, row, step, operation):
        args = step.arguments(row["data"])
        async with asyncio.timeout(max(0, row["due"] - time.time())):
            if isinstance(step.handler, str):
                schema = self.registry.ai.entries["agent", step.handler].schema
                if "request_id" in schema.model_fields:
                    args["request_id"] = UUID(operation)
                flow = self.definition(row)
                token = run_budget.set((row["id"], flow.max_tokens, flow.max_microusd))
                try:
                    return await self.registry.ai.call(env, "agent", step.handler, args)
                finally:
                    run_budget.reset(token)
            return await step.handler(env, args, operation)

    def dispatch(self, env, row, step, operation):
        # The marker is durable before any network I/O. Never replay an ambiguous send.
        try:
            result = asyncio.run(self.invoke(env, row, step, operation))
            with self.store.atomic() as db:
                if not queries.lock_dispatch(db, row["id"], row["lease"]):
                    return
                if time.time() > row["due"]:
                    raise TimeoutError
                self.complete(db, row, step, result)
                self.audit(db, env, row["id"], "external_completed")
        except Exception as exc:
            blocked = (
                isinstance(step.handler, str)
                and isinstance(exc, ServiceError)
                and exc.code
                in {"daily_budget_exceeded", "budget_price_missing", "unknown_route_provider"}
            )
            state = "failed" if blocked else "uncertain"
            with self.store.atomic() as db:
                queries.dispatch_error(
                    db,
                    state,
                    exc.code if blocked else "external_unconfirmed",
                    row["id"],
                    row["lease"],
                )
                self.audit(db, env, row["id"], state)

    def tick(self):
        claim = self.claim()
        if not claim:
            return False
        dispatch = None
        with self.store.atomic() as db:
            row = queries.lock_claim(db, claim)
            if not row:
                return False
            env = self.registry.env(
                dict(
                    tenant_id=row["tenant"],
                    subject_id=row["owner_id"],
                    credential_digest=row["credential"],
                ),
                row["workspace"],
            )
            flow = None
            try:
                with db.transaction():
                    flow = self.definition(row)
                    if row["attempts"] > flow.attempts or row["transitions"] >= flow.max_steps:
                        raise ServiceError(409, "workflow_limit")
                    require(env.current(), flow.role, env.workspace)
                    queries.set_timeout(db, f"{flow.timeout}s")
                    step = flow.steps[row["step"]]
                    started = time.monotonic()
                    data = row["data"]
                    if isinstance(step, External):
                        if not all(k in data for k in step.inputs):
                            raise ServiceError(422, "missing_input")
                        if isinstance(step.handler, str):
                            agent = self.registry.ai.entries["agent", step.handler]
                            require(env.current(), agent.role, env.workspace)
                            try:
                                agent.schema.model_validate(
                                    step.arguments(data), strict=True, extra="forbid"
                                )
                            except ValidationError:
                                raise ServiceError(422, "invalid_agent_input") from None
                        operation = str(uuid5(UUID(row["id"]), str(row["transitions"])))
                        state = "dispatching"
                        queries.dispatch(db, operation, row["id"])
                        dispatch = (env, row, step, operation)
                    elif isinstance(step, Approval):
                        target, state = row["step"], "waiting"
                    else:
                        target = step(env, data)
                        state = "succeeded" if target is None else "queued"
                        if target is not None and target not in flow.steps:
                            raise ServiceError(409, "invalid_next_step")
                    if time.monotonic() - started > flow.timeout or time.time() > row["due"]:
                        raise TimeoutError
                    if not dispatch:
                        queries.advance(
                            db,
                            step=target or row["step"],
                            state=state,
                            data=encode(data),
                            now=time.time(),
                            key=row["id"],
                        )
            except Exception as exc:
                dispatch = None
                permanent = isinstance(exc, ServiceError) and exc.status < 500
                error = (
                    "access_denied"
                    if permanent and exc.status in (401, 403, 404)
                    else "invalid_step"
                    if permanent
                    else "timeout"
                    if isinstance(exc, (QueryCanceled, TimeoutError))
                    else "step_failed"
                )
                retry = flow and not permanent and row["attempts"] < flow.attempts
                state = "queued" if retry else "failed"
                queries.fail(
                    db, state, error, time.time() + 2 ** min(row["attempts"], 9), row["id"]
                )
            self.audit(db, env, row["id"], state)
        if dispatch:
            self.dispatch(*dispatch)
        return True
