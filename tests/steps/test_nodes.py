"""The node probe runs through pubtest's `I run`. Its tailnet status comes from a
stand-in LocalAPI on a Unix socket; Netdata answers through pubtest's fake "netdata"
service standing as the sidecar's outbound proxy, keyed by each request's full URL;
BigQuery, Cloud Monitoring and the token server are fakes too."""

from __future__ import annotations

import json
import os
import signal
import socketserver
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from observability import nodes
from observability.nodes import HEARTBEAT
from pubtest.steps.fakes import fake
from pytest_bdd import given, parsers, scenarios, then, when

scenarios("../features/nodes.feature")

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
SUFFIX = "tail00000.tailnet.test"
PROBES = "POST /projects/example/datasets/observability/tables/node_probes/insertAll"
CHECKS = "POST /projects/example/datasets/observability/tables/node_checks/insertAll"
SERIES = "POST /projects/example/timeSeries"
TAKEN = {"kind": "bigquery#tableDataInsertAllResponse"}


class _UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def serve_status(ctx, monkeypatch, status: int, body: dict) -> None:
    """A LocalAPI on a Unix socket, answering /localapi/v0/status."""
    folder = tempfile.mkdtemp(prefix="ts-")
    path = os.path.join(folder, "s.sock")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            data = json.dumps(body).encode() if self.path == "/localapi/v0/status" else b""
            self.send_response(status if self.path == "/localapi/v0/status" else 404)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def address_string(self):
            return "local"

        def log_message(self, *args):
            pass

    server = _UnixServer(path, Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def stop() -> None:
        server.shutdown()
        server.server_close()

    ctx.cleanup(stop)
    monkeypatch.setenv("NODE_PROBE_SOCKET", path)


@given("the tailnet status lists")
def tailnet_status(ctx, monkeypatch, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    peers = {}
    for n, row in enumerate(rows):
        entry = dict(zip(columns, row))
        peers[f"nodekey:{n}"] = {
            "HostName": entry["node"], "DNSName": f"{entry['node']}.{SUFFIX}.",
            "Tags": [f"tag:{t}" for t in entry["tags"].split(",") if t] or None,
            "Online": entry["online"] == "true", "LastSeen": entry["last_seen"] or "0001-01-01T00:00:00Z"}
    serve_status(ctx, monkeypatch, 200, {"MagicDNSSuffix": SUFFIX, "CurrentTailnet": {"Name": "example.github"},
                                         "Peer": peers})
    proxy = fake(ctx, monkeypatch, "netdata")
    monkeypatch.setenv("NODE_PROBE_PROXY", proxy.url)


@given("the tailnet status cannot be read")
def no_status(ctx, monkeypatch) -> None:
    serve_status(ctx, monkeypatch, 503, {})


def netdata_url(node: str, path: str) -> str:
    return f"GET http://{node}.{SUFFIX}:19999{path}"


def fixture(name: str) -> str:
    return (FIXTURES / f"{name}.json").read_text()


@given(parsers.re(r'"(?P<node>[^"]+)" Netdata answers with the hand-written "(?P<charts>[^"]+)" and '
                  r'(?:no alarm|the alarms "(?P<alarms>[^"]+)")$'))
def netdata_answers(ctx, monkeypatch, node: str, charts: str, alarms: str | None) -> None:
    proxy = fake(ctx, monkeypatch, "netdata")
    proxy.answer(netdata_url(node, "/api/v1/alarms"), 200, fixture(alarms) if alarms else '{"alarms": {}}')
    proxy.answer(netdata_url(node, "/api/v1/allmetrics"), 200, fixture(charts))


@given(parsers.parse('the token server gives the token "{token}"'))
def token_server(ctx, monkeypatch, token: str) -> None:
    server = fake(ctx, monkeypatch, "token")
    server.answers["GET /token"] = [(200, json.dumps({"access_token": token}), {})]
    monkeypatch.setenv("NODE_PROBE_TOKEN_API", f"{server.url}/token")


@given("BigQuery takes every node row")
def takes_rows(ctx, monkeypatch) -> None:
    bigquery = fake(ctx, monkeypatch, "bigquery")
    bigquery.answers[PROBES] = [(200, json.dumps(TAKEN), {})]
    bigquery.answers[CHECKS] = [(200, json.dumps(TAKEN), {})]
    monkeypatch.setenv("NODE_PROBE_BIGQUERY_API", bigquery.url)


@given(parsers.parse('BigQuery refuses every node row as "{reason}"'))
def refuses_rows(ctx, monkeypatch, reason: str) -> None:
    refused = {"insertErrors": [{"index": i, "errors": [{"reason": reason}]} for i in range(3)]}
    fake(ctx, monkeypatch, "bigquery").answers[PROBES] = [(200, json.dumps(refused), {})]


@given("Cloud Monitoring takes every heartbeat")
def takes_beats(ctx, monkeypatch) -> None:
    monitoring = fake(ctx, monkeypatch, "monitoring")
    monitoring.answers[SERIES] = [(200, "{}", {})]
    monkeypatch.setenv("NODE_PROBE_MONITORING_API", monitoring.url)


def sent(ctx, table: str) -> list[dict]:
    bodies = [json.loads(r["body"]) for r in ctx.fakes["bigquery"].requests if f"/tables/{table}/" in r["path"]]
    return [row["json"] for body in bodies for row in body["rows"]]


def shown(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def compare(got: list[dict], datatable: list[list[str]]) -> None:
    columns, *wanted = datatable
    seen = [{c: shown(row.get(c)) for c in columns} for row in got]
    assert seen == [dict(zip(columns, row)) for row in wanted], seen


@then("BigQuery was sent the node rows:")
def node_rows(ctx, datatable: list[list[str]]) -> None:
    rows = sent(ctx, "node_probes")
    compare(rows, datatable)
    assert len({row["pass"] for row in rows}) == 1 and all(row["tailnet"] == "example.github" for row in rows), rows


@then("BigQuery was sent the check rows:")
def check_rows(ctx, datatable: list[list[str]]) -> None:
    compare(sent(ctx, "node_checks"), datatable)


@then("Cloud Monitoring was sent heartbeats for")
def heartbeats(ctx, datatable: list[list[str]]) -> None:
    bodies = [json.loads(r["body"]) for r in ctx.fakes["monitoring"].requests]
    series = [s for body in bodies for s in body["timeSeries"]]
    assert all(s["metric"]["type"] == HEARTBEAT for s in series), series
    assert all(s["metric"]["labels"]["instance"] == s["metric"]["labels"]["sender"] for s in series), series
    got = [{"project": s["metric"]["labels"]["project"], "sender": s["metric"]["labels"]["sender"]} for s in series]
    columns, *wanted = datatable
    assert got == [dict(zip(columns, row)) for row in wanted], got


@when("the node probe runs on, and is told to stop during its first pass")
def told_to_stop(ctx, monkeypatch) -> None:
    one_pass, before = nodes.one_pass, signal.getsignal(signal.SIGTERM)

    def passes(*args) -> int:
        os.kill(os.getpid(), signal.SIGTERM)
        return one_pass(*args)
    monkeypatch.setattr(nodes, "one_pass", passes)
    started = time.monotonic()
    try:
        ctx.code = nodes.main(["--timeout", "1"], token=lambda: "ya29.test")
    finally:
        signal.signal(signal.SIGTERM, before)
    ctx.took = time.monotonic() - started


@then("it went within 5 seconds, its pass recorded")
def went(ctx) -> None:
    assert ctx.code == 0 and ctx.took < 5, (ctx.code, ctx.took)
    assert len(sent(ctx, "node_probes")) == 3
