"""Steps for the console's Health paths: the app as the pod builds it (page.main.build), with
the stand-in BigQuery and storage of test_evaluate, a realm of its own, and a clock that the
scenario moves."""

from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timedelta

import pytest
import yaml
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from integrations.calls import Response
from pubtest.http import asgi
from pytest_bdd import given, parsers, scenarios, then, when

from observability import rules, services, store
from observability.evaluate import Signal
from observability.page.main import build

from .local_bigquery import DAY, Warehouse
from .test_evaluate import ROOT, STORAGE, Google, _ran, made_key

scenarios("../features/health.feature")

ISSUER, AUDIENCE = "https://sign-in.example.test/realms/team", "https://observability.example.test"
NOW = datetime.fromisoformat(f"{DAY}T10:30:00+00:00")
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def moment(clock: str) -> datetime:
    return datetime.fromisoformat(f"{DAY}T{clock}:00+00:00")


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class World:
    """What the pod reaches, the token it is sent, and the time."""

    def __init__(self, google: Google):
        self.google, self.now = google, NOW
        self.down: set[str] = set()
        self.asked = 0
        self.claims: dict | None = {"iss": ISSUER, "aud": AUDIENCE, "azp": "console", "sub": "u1", "exp": 4e9,
                                    "email": "ada@example.com", "email_verified": True, "access": []}
        self.services: dict = {}

    def send(self, request, timeout: float) -> Response:
        if request.url.startswith(ISSUER):
            n = KEY.public_key().public_numbers()
            return Response(200, json.dumps({"keys": [{"kid": "k", "kty": "RSA", "use": "sig",
                                                       "n": b64(n.n.to_bytes(256, "big")), "e": "AQAB"}]}).encode())
        storage = request.url.startswith(STORAGE)
        if ("storage" if storage else "bigquery") in self.down:
            return Response(400, b'{"error": {"message": "down"}}')
        self.asked += request.url.endswith("/queries")
        return self.google.send(request, timeout)

    def authorization(self) -> str:
        if self.claims is None:
            return ""
        body = b64(b'{"alg": "RS256", "kid": "k"}') + "." + b64(json.dumps(self.claims).encode())
        return "Bearer " + body + "." + b64(KEY.sign(body.encode(), padding.PKCS1v15(), hashes.SHA256()))


@pytest.fixture
def warehouse() -> Warehouse:
    found = Warehouse()
    found.signals([])
    return found


@pytest.fixture
def google(warehouse: Warehouse) -> Google:
    return Google(warehouse)


@pytest.fixture
def world(google: Google) -> World:
    return World(google)


@pytest.fixture
def http_client(tmp_path, world: World):
    """The pod's app, built at the first request, once every Given has been said."""
    made: list = []

    def send(method, path, headers, body):
        if not made:
            (tmp_path / "key.json").write_text(json.dumps(made_key()), encoding="utf-8")
            made.append(build({
                "OBSERVABILITY_DATASETS": "calls_example", "OBSERVABILITY_SERVICES": json.dumps(world.services) if world.services else "",
                "OBSERVABILITY_GOOGLE_CREDENTIAL_FILE": str(tmp_path / "key.json"),
                "OBSERVABILITY_STORAGE_URL": STORAGE, "OBSERVABILITY_TOKEN_ISSUER": ISSUER,
                "OBSERVABILITY_TOKEN_AUDIENCE": AUDIENCE, "OBSERVABILITY_TOKEN_CLIENT": "console",
            }, transport=world, storage_token="storage-token", clock=lambda: world.now))
        return asgi(made[0])(method, path, headers, body)

    return send


# --- Givens


@given("the services are:")
def the_services(world: World, datatable) -> None:
    head, *rows = datatable
    for row in (dict(zip(head, r)) for r in rows):
        world.services[row["service"]] = {
            "repository": row["repository"] or None, "project": row["project"], "kind": row["kind"],
            "uptime": {"tier": "tight", "seconds": 600, "address": row["address"],
                       **({} if row["service"] == "shop" else {"recovery_seconds": 1200})} if row["address"] else None,
            "senders": {s: {"tier": "tight", "seconds": 120} for s in row["senders"].split(", ") if s}}


@given("no services are configured")
def no_services(world: World) -> None:
    world.services = {}


@given(parsers.parse('the person asking has the role "{role}"'))
def role(world: World, role: str) -> None:
    world.claims["access"] = [role]


@given(parsers.parse("the token is {which}"))
def token(world: World, which: str) -> None:
    changed = {"meant for another": {"aud": "https://other.example.test"}, "another client's": {"azp": "cli"},
               "without the role": {"access": ["convergence"]}}
    world.claims = None if which == "missing" else {**world.claims, **changed[which]}


@given(parsers.parse("the rules ran at {clock}, and every one worked"))
def ran(google: Google, clock: str) -> None:
    _ran(google, clock, {})


@given(parsers.parse('the rules ran at {clock}, and "{rule}" had failed since {since}'))
def ran_failing(google: Google, clock: str, rule: str, since: str) -> None:
    _ran(google, clock, {rule: {"since": f"{DAY}T{since}:00Z", "why": "HTTP 400"}})


@given("the rules never ran")
def never_ran(google: Google) -> None:
    google.storage.runs.head = None


def _evidence(text: str) -> dict:
    return dict([text.split("=", 1)]) if text else {}


@given("these signals are open:")
@given("these signals ended:")
def signals(warehouse: Warehouse, datatable) -> None:
    head, *rows = datatable
    for row in (dict(zip(head, r)) for r in rows):
        start = {"rule_id": row["rule"], "subject": row["subject"], "severity": row["severity"],
                 "started_at": f"{row['since']}:00", "evidence": _evidence(row["evidence"])}
        warehouse.signals([start] + ([{**start, "ended_at": f"{row['ended']}:00"}] if "ended" in row else []))


@given(parsers.parse('the inbox holds the start of "{rule}" for "{subject}" at {clock}'))
def pending_start(google: Google, rule: str, subject: str, clock: str) -> None:
    _pending(google, Signal(rule, "1", subject, "warning", moment(clock), None, {}, moment(clock)))


@given(parsers.parse('the inbox holds the end of "{rule}" for "{subject}" from {clock}'))
def pending_end(google: Google, rule: str, subject: str, clock: str) -> None:
    _pending(google, Signal(rule, "1", subject, "warning", moment(clock), moment("10:28"), {}, moment("10:28")))


def _pending(google: Google, signal: Signal) -> None:
    data = store.encode([signal])
    google.storage.files[store.place(signal.emitted_at, data)] = data


@given("the notifier dealt with:")
def dealt(google: Google, datatable) -> None:
    """Its start and its end: a time it was posted at, "left out", "old" for an older version's, or nothing."""
    kept: dict[str, dict] = {}
    for rule, subject, since, *whats in datatable[1:]:
        signal = kept[json.dumps([rule, subject, moment(since).isoformat()])] = {}
        for what, said in zip(("open", "ended"), whats):
            if said:
                signal[what] = moment(said if ":" in said else since).isoformat()
            if said and said != "old":
                signal.setdefault("slack", {})[what] = said != "left out"
    google.storage.posted = json.dumps({"started": moment("00:01").isoformat(), "signals": kept}).encode()


@given("what the notifier keeps can't be read")
def unreadable(google: Google) -> None:
    google.storage.posted = b"[]"


@given(parsers.parse('"{rule}" of "{subject}" began {began:d} days ago and ended {ended:d} days ago'))
def long_ago(warehouse: Warehouse, rule: str, subject: str, began: int, ended: int) -> None:
    start = {"rule_id": rule, "subject": subject, "severity": "warning", "evidence": {},
             "started_at": (NOW - timedelta(days=began)).replace(tzinfo=None).isoformat()}
    warehouse.signals([start, {**start, "ended_at": (NOW - timedelta(days=ended)).replace(tzinfo=None).isoformat()}])


@given("storage doesn't answer")
def storage_down(world: World) -> None:
    world.down.add("storage")


@given("BigQuery doesn't answer")
@when("BigQuery stops answering")
def bigquery_down(world: World) -> None:
    world.down.add("bigquery")


@given(parsers.parse('the dataset "{dataset}" holds "{fixture}"'))
def holds(warehouse: Warehouse, dataset: str, fixture: str) -> None:
    warehouse.load(dataset, fixture)


@given("Cloud Monitoring sent these notifications:")
def notifications(warehouse: Warehouse, datatable) -> None:
    head, *rows = datatable
    warehouse.incidents([{**{k: row[k] for k in ("incident", "service", "kind", "state", "started")}, "at": row["sent"], "sender": "none",
                          "ended_at": row["ended"]} for row in (dict(zip(head, r)) for r in rows)])


@given("the uptime probe recorded:")
def probed(warehouse: Warehouse, datatable) -> None:
    head, *rows = datatable
    warehouse.uptime_probes([dict(zip(head, r)) for r in rows])


# --- Whens


def _ask(ctx, http_client, path: str, headers: dict[str, str]) -> None:
    def asked():
        answer = http_client("GET", path, headers, None)
        ctx.status = answer.status
        return json.loads(answer.body)

    ctx.attempt(asked)


@when(parsers.parse('the console asks for "{path}"'))
def ask(ctx, http_client, world: World, path: str) -> None:
    _ask(ctx, http_client, path, {"Authorization": world.authorization()})


@when(parsers.parse('{seconds:d} seconds later the console asks for "{path}"'))
def ask_later(ctx, http_client, world: World, seconds: int, path: str) -> None:
    world.now += timedelta(seconds=seconds)
    ask(ctx, http_client, world, path)


@when(parsers.parse('"{path}" is asked for with X-Forwarded-Email and X-Forwarded-Groups'))
def ask_forwarded(ctx, http_client, path: str) -> None:
    _ask(ctx, http_client, path, {"X-Forwarded-Email": "ada@example.com", "X-Forwarded-Groups": "observability"})


@when(parsers.parse("the services are read from '{text}'"))
def read_services(ctx, text: str) -> None:
    ctx.attempt(lambda: services.parse(text))


@when("the proxy's open paths are matched")
def proxy(ctx) -> None:
    parts = list(yaml.safe_load_all((ROOT / "k8s/oauth2-proxy.yaml").read_text(encoding="utf-8")))
    args = next(p for p in parts if p["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]["args"]
    routes = [a.split("=GET=", 1)[1] for a in args if a.startswith("--skip-auth-route=")]
    paths = ["/healthz", "/console/health", "/console/health/chart", "/console/health/slas", "/console/health/services/example",
             "/console/health/services/acme/library", "/console/health/services/a/b/c", "/console/other",
             "/trends/integrations/", "/signals/drops/20261101T102000Z/a"]
    ctx.attempt(lambda: [{"path": p, "open": str(any(re.search(r, p) for r in routes)).lower()} for p in paths])


# --- Thens


@then(parsers.parse("the answer is {status:d}"))
def answered(ctx, status: int) -> None:
    assert ctx.status == status, ctx.outcome


@then("the services are:")
def cards(ctx, datatable) -> None:
    head, *rows = datatable
    found = [{**c, "since": c["since"][11:16], "signals": ", ".join(s["rule"] for s in c["signals"])}
             for c in ctx.outcome.value["services"]]
    assert [[c[h] for h in head] for c in found] == rows


@then("there are no services")
def no_cards(ctx) -> None:
    assert ctx.outcome.value["services"] == []


@then(parsers.parse('"{which}" lists "{text}"'))
@then(parsers.re(r'"(?P<which>\w+)" lists "(?P<text>)"'))
def lists(ctx, which: str, text: str) -> None:
    assert ", ".join(f"{s['rule']} of {s['about']}" for s in ctx.outcome.value[which]) == text


@then("it is sure")
def sure(ctx) -> None:
    assert ctx.outcome.value["sure"] is True, ctx.outcome.value


@then("it is not sure")
def not_sure(ctx) -> None:
    assert ctx.outcome.value["sure"] is False, ctx.outcome.value


@then(parsers.parse('it says that "{rule}" failed since {since}'))
def says_failed(ctx, rule: str, since: str) -> None:
    assert ctx.outcome.value["failed"] == [{"rule": rule, "summary": rules.load()[rule].summary,
                                            "since": f"{DAY}T{since}:00Z", "why": "HTTP 400"}]


@then("its first signal has:")
def first_signal(ctx, datatable) -> None:
    signal = ctx.outcome.value["services"][0]["signals"][0]
    shown = {k: "" if v is None else str(v).lower() if isinstance(v, bool) else v for k, v in signal.items()}
    assert [[field, shown[field]] for field, _ in datatable[1:]] == datatable[1:]


@then("Slack was told:")
def told_slack(ctx, datatable) -> None:
    def said(one: dict | None) -> str:
        return "" if one is None else one["at"][11:16] if one["state"] == "told" else one["state"]

    found = ctx.outcome.value
    assert [[s["rule"], said(s["slack"]["began"]), said(s["slack"]["ended"])] for s in found["open"] + found["ended"]
            ] == datatable[1:]


@then("its first signal says what the rule's file does")
def first_words(ctx) -> None:
    signal = ctx.outcome.value["services"][0]["signals"][0]
    rule = rules.load()[signal["rule"]]
    assert (signal["summary"], signal["restore"], signal["evidence"]) == (rule.summary, rule.restore, {"sender_prefix": "app"})


@then("it has points")
def points(ctx) -> None:
    found = ctx.outcome.value["points"]
    assert found and all(p["at"].startswith(DAY) and p["value"] >= 0 for p in found), ctx.outcome.value


@then(parsers.re(r"BigQuery was asked (?P<count>\d+) times?"))
def asked(world: World, count: str) -> None:
    assert world.asked == int(count)


def _slas(ctx) -> dict[str, dict]:
    return {s["name"]: s for s in ctx.outcome.value["services"]}


@then("the SLAs are:")
def the_slas(ctx, datatable) -> None:
    def said(promise: dict | None) -> str:
        return f"{promise['tier']} {promise['seconds']}" if promise else ""

    head, *rows = datatable
    found = [{**s, "back within": str((s["uptime"] or {}).get("recovery") or ""), "uptime": said(s["uptime"]), "senders": ", ".join(f"{x['name']} {said(x)}" for x in s["senders"]),
              "outages": "unknown" if s["outages"] is None else ""} for s in ctx.outcome.value["services"]]
    assert [[s[h] for h in head] for s in found] == rows


@then(parsers.parse('the outages of "{name}" are:'))
def the_outages(ctx, name: str, datatable) -> None:
    head, *rows = datatable
    assert [[str(o[h] or "") for h in head] for o in _slas(ctx)[name]["outages"]] == rows


@then(parsers.parse('the outages of "{name}" are not known'))
def no_outages(ctx, name: str) -> None:
    assert _slas(ctx)[name]["outages"] is None


@then(parsers.parse('it says that "{part}" is missing'))
def missing(ctx, part: str) -> None:
    assert ctx.outcome.value["unanswered"] == [part]


@then("the sites answered:")
def answers(ctx, datatable) -> None:
    head, *rows = datatable
    found = [{"name": s["name"], **s["answer"], "at": s["answer"]["at"][11:16], "up": str(s["answer"]["up"]).lower()}
             for s in ctx.outcome.value["services"] if s["answer"]]
    assert [[a[h] for h in head] for a in found] == rows


@then(parsers.parse('"{name}" at "{address}" is probed and has no SLA'))
def no_sla(ctx, name: str, address: str) -> None:
    assert [(o["name"], o["address"], o["answer"]["up"]) for o in ctx.outcome.value["others"]] == [(name, address, True)]
