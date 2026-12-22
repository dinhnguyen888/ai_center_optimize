"""Per-agent routes and atomic daily reservations for ChatGraph."""
import json
import os
from contextvars import ContextVar
from decimal import Decimal
from uuid import uuid4

from ceca_center.models.schemas import ServiceError
from .metrics import cost

run_budget = ContextVar("run_budget", default=(None, 0, 0))


class Router:
    def __init__(self, registry):
        self.registry = registry
        self.store = registry.store
        self.policies = json.loads(os.getenv("AI_AGENT_POLICIES", "{}"))
        if not isinstance(self.policies, dict):
            raise ValueError("Expected AI_AGENT_POLICIES object")
        for agent, policy in self.policies.items():
            if (not agent or not isinstance(policy, dict)
                    or set(policy) - {"providers", "daily_microusd", "daily_tokens"}):
                raise ValueError("Invalid agent policy")
            names = policy.get("providers", [])
            if (not isinstance(names, list) or len(names) != len(set(names))
                    or any(not isinstance(n, str) or not n or n == "chat.default" for n in names)):
                raise ValueError("Expected distinct named providers")
            for key in ("daily_microusd", "daily_tokens"):
                if type(policy.get(key, 0)) is not int or policy.get(key, 0) < 0:
                    raise ValueError(key)
        for key in ("daily_microusd", "daily_tokens"):
            registry.config.declare("ai_base." + key, 0, role="config_admin",
                                    validate=lambda n: 0 <= n <= 2**63-1)
        with self.store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS ai_spend (
                id TEXT PRIMARY KEY, tenant TEXT, workspace TEXT, agent TEXT,
                day DATE DEFAULT (now() AT TIME ZONE 'UTC')::date,
                tokens BIGINT, usd NUMERIC, pending BOOLEAN DEFAULT true);
                ALTER TABLE ai_spend ADD COLUMN IF NOT EXISTS run_id TEXT;
                CREATE INDEX IF NOT EXISTS ai_spend_day ON ai_spend(tenant,workspace,day);
                CREATE INDEX IF NOT EXISTS ai_spend_run ON ai_spend(run_id) WHERE run_id IS NOT NULL""")

    def routes(self, agent, default):
        names = self.policies.get(agent, {}).get("providers") or [default]
        if any(name not in self.registry.ai.provider_models for name in names):
            raise ServiceError(503, "unknown_route_provider")
        return names

    def reserve(self, env, agent, provider, messages):
        env.current()
        config = self.registry.config
        policy = self.policies.get(agent, {})
        run_id, run_tokens, run_price = run_budget.get()
        limits = [(None, None, config.get_param(env, "ai_base.daily_tokens"),
                   config.get_param(env, "ai_base.daily_microusd")),
                  (agent, None, policy.get("daily_tokens", 0), policy.get("daily_microusd", 0)),
                  (None, run_id, run_tokens, run_price)]
        if not any(tokens or price for _, _, tokens, price in limits):
            return None
        # Conservative estimate, not a tokenizer. Unknown usage retains the reservation.
        pair = [len(json.dumps(messages, ensure_ascii=False).encode()) + 16 * len(messages),
                self.store.settings.provider_output_tokens]
        charge = cost(provider, pair)
        key = str(uuid4())
        scope = (env.tenant, env.workspace)
        with self.store.atomic() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                       (json.dumps(scope),))
            for name, run, tokens, price in limits:
                if not (tokens or price):
                    continue
                spent = db.execute("""SELECT COALESCE(sum(tokens),0) AS used_tokens,
                    COALESCE(sum(usd),0) AS used_usd, count(*)-count(usd) AS unpriced
                    FROM ai_spend WHERE tenant=%s AND workspace=%s
                    AND ((%s::text IS NULL AND day=(now() AT TIME ZONE 'UTC')::date) OR run_id=%s)
                    AND (%s::text IS NULL OR agent=%s)""", (*scope, run, run, name, name)).fetchone()
                if price and (charge is None or spent["unpriced"]):
                    raise ServiceError(503, "budget_price_missing")
                if ((tokens and spent["used_tokens"] + sum(pair) > tokens)
                        or (price and spent["used_usd"] + charge > Decimal(price)/1000000)):
                    raise ServiceError(429, "daily_budget_exceeded")
            db.execute("""INSERT INTO ai_spend(id,tenant,workspace,agent,tokens,usd,run_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""", (key, *scope, agent, sum(pair), charge, run_id))
        return key

    def settle(self, key, provider, counts):
        if not key or None in counts:
            return
        with self.store.connect() as db:
            db.execute("UPDATE ai_spend SET tokens=%s,usd=%s,pending=false WHERE id=%s AND pending",
                       (sum(counts), cost(provider, counts), key))

