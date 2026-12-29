"""What the page's pod runs: observability.page.main:app."""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from observability import config, rules, senders, services, thresholds, told
from observability.cli import GOOGLE_FILE, RUNS_TENANT, STORAGE, TENANT, TOKEN_FILE, credential
from observability.page import console, slas
from observability.page.app import create_app
from observability.page.health import Health, Kept, reading
from observability.page.queries import chart, signal, trends
from observability.page.slas import Slas
from observability.store import Runs, Store

# The realm whose tokens the console passes on, this service's name in them, and the
# console's own client there.
ISSUER, AUDIENCE, CLIENT = "OBSERVABILITY_TOKEN_ISSUER", "OBSERVABILITY_TOKEN_AUDIENCE", "OBSERVABILITY_TOKEN_CLIENT"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def build(env: Mapping[str, str], *, transport: Any = None, storage_token: Any = None, clock: Any = _now):
    from integrations.calls import Caller
    from integrations.clients.storage import Storage
    from integrations.team_realm import TeamRealm

    from observability.bigquery import Warehouse

    datasets = config.datasets(env[config.VARIABLE])
    expected = senders.parse(env.get(senders.VARIABLE, ""), datasets)
    caller = Caller("Sustenaut/observability", "page", transport=transport)
    query = Warehouse(caller, credential(env[GOOGLE_FILE])).query
    every = thresholds.effective(env.get(thresholds.VARIABLE, ""), rules.load())
    silent = {tier: timedelta(minutes=numbers["silent_minutes"])
              for tier, numbers in thresholds.tiers(env.get(thresholds.VARIABLE, "")).items()}
    app = create_app(
        lambda: trends(query, datasets, expected, clock(), silent),
        lambda rule_id, subject, started: signal(query, datasets, every, rule_id, subject, started, clock()))
    storage = Storage(caller, TENANT, base_url=env[STORAGE], token=storage_token,
                      token_file=None if storage_token else Path(TOKEN_FILE))
    known = services.parse(env.get(services.VARIABLE, ""))
    health = Health(Kept(reading(query, Store(storage).pending, Runs(storage.for_tenant(RUNS_TENANT)).latest,
                                 told.Told(storage.for_tenant(told.TENANT)).latest, clock), clock),
                    every, known,
                    lambda rule, subject, since, until: chart(query, datasets, rule, subject, since, until), clock)
    realm = TeamRealm(caller, issuer=env[ISSUER], audience=env[AUDIENCE], client=env[CLIENT],
                      clock=lambda: clock().timestamp())
    console.add(app, health, Slas(Kept(slas.reading(query, clock), clock), known), realm.person)
    return app


app = build(os.environ) if os.environ.get(GOOGLE_FILE) else None
