"""The node probe: whether each watched tailnet node is up, and healthy, seen from the cluster.

observability's node-probe runs beside a tailscale sidecar in userspace mode, which
joins the tailnet as tag:node-health (Sustenaut/shared-infra's infra/node-health.tf
and tailnet-policy.hujson: it may reach the watched nodes' Netdata on tcp:19999, and
nothing reaches it). Every pass, five minutes apart, it:

1. reads the sidecar's tailnet status (its LocalAPI, over the shared socket): every
   peer carrying a watched tag, whether the control plane has it online, and when it
   was last seen;
2. reads each online node's Netdata through the sidecar's outbound HTTP proxy: its
   raised alarms (/api/v1/alarms) and the charts NODE_PROBE allows
   (/api/v1/allmetrics?format=json&filter=...), from which come each mount's disk use,
   the stamp files' ages and the local HTTP checks;
3. appends one row per node to observability.node_probes and one per check to
   observability.node_checks, streamed in as observability-node-probe, which may only
   append (Workload Identity: no key);
4. writes the heartbeat metric for itself (sender node-probe) and, as each node, for
   every node that passed its paging checks: online, its Netdata read, and every HTTP
   check answering. So a node's beat means "nothing here needs a page", not only "it is
   up": the SLA block's absence alert pages when it stops, and the node_* signals
   carry the detail to Slack.

It keeps no state; the rules node_silent, node_unreadable, node_alert,
node_alert_warning, node_disk_high, node_stamp_stale and node_service_down read the
rows. Which tags are watched, the project each maps to, and the checks are
configuration, never in this repository: NODE_PROBE is JSON,

    {"tags": {"schryer-eu": "schryer-eu", "home-node": "schryer-eu"},
     "filter": "disk_space.* filecheck_* httpcheck_*",
     "stamps": [{"name": "backup", "chart": "filecheck_stamps.file_mtime_ago",
                 "dimension": "backup", "max_age_minutes": 2160}],
     "http": [{"name": "immich", "chart": "httpcheck_immich.status", "dimension": "success"}]}

A stamp or HTTP check a node's Netdata doesn't chart is not that node's; disk use is
every disk_space.* chart's used / (used + avail).

    python -m observability.nodes --once
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import quote, urlencode, urlunsplit

CONFIG = "NODE_PROBE"
# The sidecar's LocalAPI socket, on the volume the two containers share.
SOCKET = "NODE_PROBE_SOCKET"
DEFAULT_SOCKET = "/var/run/tailscale/tailscaled.sock"
# The sidecar's outbound HTTP proxy (TS_OUTBOUND_HTTP_PROXY_LISTEN).
PROXY = "NODE_PROBE_PROXY"
DEFAULT_PROXY = "http://127.0.0.1:1055"
NETDATA_PORT = 19999
NETDATA_SCHEME = "http"
# Where rows go: project.dataset, which holds node_probes and node_checks.
DATASET = "NODE_PROBE_DATASET"
# The Google project the heartbeat metric is written in.
METRIC_PROJECT = "NODE_PROBE_METRIC_PROJECT"
GOOGLE_FILE = "OBSERVABILITY_GOOGLE_CREDENTIAL_FILE"
# The heartbeat's own credential: sustenaut-heartbeat, the one account every sender writes
# the metric as (shared-infra's services-identity.tf), which may write metrics and nothing else.
HEARTBEAT_FILE = "NODE_PROBE_HEARTBEAT_CREDENTIAL_FILE"
HEARTBEAT_SCOPE = "https://www.googleapis.com/auth/monitoring.write"
# The suite points these at local stand-ins.
BIGQUERY_API = "NODE_PROBE_BIGQUERY_API"
# A token server answering {"access_token"} to a GET, in place of Workload Identity:
# the suite's stand-in, as the uptime probe's metadata server.
TOKEN_API = "NODE_PROBE_TOKEN_API"
MONITORING_API = "NODE_PROBE_MONITORING_API"
INSERT_ALL = "https://bigquery.googleapis.com/bigquery/v2/projects/{}/datasets/{}/tables/{}/insertAll"
TIME_SERIES = "https://monitoring.googleapis.com/v3/projects/{}/timeSeries"
HEARTBEAT = "custom.googleapis.com/sustenaut/heartbeat"
SELF = "node-probe"
SCOPE = "https://www.googleapis.com/auth/cloud-platform"
USER_AGENT = "Sustenaut observability node probe"
KEYS = {"tags", "filter", "stamps", "http"}
EVERY_SECONDS = 300


@dataclass(frozen=True)
class Stamp:
    name: str
    chart: str
    dimension: str
    max_age_minutes: float


@dataclass(frozen=True)
class HttpCheck:
    name: str
    chart: str
    dimension: str


@dataclass(frozen=True)
class Config:
    # Watched tag (without tag:) -> the project it maps to, or None.
    tags: dict[str, str | None]
    filter: str = "disk_space.*"
    stamps: tuple[Stamp, ...] = ()
    http: tuple[HttpCheck, ...] = ()


@dataclass(frozen=True)
class Peer:
    node: str
    fqdn: str
    tags: tuple[str, ...]
    online: bool
    last_seen: str | None


@dataclass
class Reading:
    """One node, as one pass found it."""

    peer: Peer
    tag: str
    project: str | None
    netdata_ok: bool = False
    netdata_error: str | None = None
    checks: list[dict] = field(default_factory=list)
    alarms: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def paging_ok(self) -> bool:
        """Online, Netdata read, and every HTTP check answering."""
        http_ok = all(c["value"] == 1 for c in self.checks if c["kind"] == "http")
        return self.peer.online and self.netdata_ok and http_ok


def _named(entry: object, keys: set[str], what: str) -> dict:
    if not isinstance(entry, dict) or set(entry) != keys or not all(
            isinstance(entry[k], str) and entry[k] for k in keys - {"max_age_minutes"}):
        raise ValueError(f"{CONFIG}: each of {what} has {', '.join(sorted(keys))}, not {json.dumps(entry)}")
    return entry


def config(text: str) -> Config:
    """NODE_PROBE, checked."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"{CONFIG} is not JSON: {error}") from None
    if not isinstance(data, dict) or set(data) - KEYS or "tags" not in data:
        raise ValueError(f"{CONFIG} is a JSON object with tags, and optionally filter, stamps and http")
    tags = data["tags"]
    if not isinstance(tags, dict) or not tags or not all(
            isinstance(k, str) and k and not k.startswith("tag:") and (v is None or isinstance(v, str) and v)
            for k, v in tags.items()):
        raise ValueError(f"{CONFIG}: tags maps each watched tag, without tag:, to its project or null")
    stamps = []
    for entry in data.get("stamps", []):
        entry = _named(entry, {"name", "chart", "dimension", "max_age_minutes"}, "stamps")
        limit = entry["max_age_minutes"]
        if not isinstance(limit, (int, float)) or isinstance(limit, bool) or limit <= 0:
            raise ValueError(f"{CONFIG}: the stamp {entry['name']}'s max_age_minutes is a number above 0")
        stamps.append(Stamp(entry["name"], entry["chart"], entry["dimension"], float(limit)))
    checks = [HttpCheck(**_named(e, {"name", "chart", "dimension"}, "http")) for e in data.get("http", [])]
    found = data.get("filter", "disk_space.*")
    if not isinstance(found, str) or not found.strip():
        raise ValueError(f"{CONFIG}: filter is Netdata's chart pattern, such as disk_space.*")
    return Config({k: v for k, v in tags.items()}, found, tuple(stamps), tuple(checks))


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("local-tailscaled.sock", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def status(path: str, timeout: float) -> dict:
    """The sidecar's tailnet status (LocalAPI /localapi/v0/status)."""
    connection = _UnixConnection(path, timeout)
    try:
        connection.request("GET", "/localapi/v0/status", headers={"Host": "local-tailscaled.sock"})
        answer = connection.getresponse()
        body = answer.read()
    finally:
        connection.close()
    if answer.status != 200:
        raise OSError(f"tailnet status: HTTP {answer.status}")
    return json.loads(body or b"{}")


def peers(found: dict) -> list[Peer]:
    """Every peer in the status, by its short name."""
    out = []
    for entry in (found.get("Peer") or {}).values():
        fqdn = str(entry.get("DNSName") or "").rstrip(".")
        node = fqdn.split(".")[0] or str(entry.get("HostName") or "")
        seen = entry.get("LastSeen")
        out.append(Peer(node, fqdn, tuple(t.removeprefix("tag:") for t in entry.get("Tags") or []),
                        bool(entry.get("Online")), seen if isinstance(seen, str) and not seen.startswith("0001") else None))
    return sorted(out, key=lambda p: p.node)


def tailnet(found: dict) -> str:
    return str((found.get("CurrentTailnet") or {}).get("Name") or found.get("MagicDNSSuffix") or "")


def watched(peer: Peer, cfg: Config) -> tuple[str, str | None] | None:
    """The peer's watched tag and its project; the first tag with a project wins, so a
    node tagged home-node and schryer-eu is schryer-eu's."""
    mine = [t for t in peer.tags if t in cfg.tags]
    if not mine:
        return None
    mapped = [t for t in mine if cfg.tags[t]]
    tag = sorted(mapped or mine)[0]
    return tag, cfg.tags[tag]


def netdata(opener: urllib.request.OpenerDirector, host: str, path: str, timeout: float) -> Any:
    # Plain HTTP inside the tailnet: WireGuard already encrypts and authenticates the
    # path, and Netdata on a node serves no TLS. The grant allows this port alone.
    request = urllib.request.Request(urlunsplit((NETDATA_SCHEME, f"{host}:{NETDATA_PORT}", *path.partition("?")[::2], "")),
                                     headers={"User-Agent": USER_AGENT})
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


def value(charts: dict, chart: str, dimension: str) -> float | None:
    found = ((charts.get(chart) or {}).get("dimensions") or {}).get(dimension) or {}
    number = found.get("value")
    return float(number) if isinstance(number, (int, float)) and not isinstance(number, bool) else None


def checks(charts: dict, alarms: dict, cfg: Config) -> list[dict]:
    """The checks one node's Netdata answers: disk, stamp, http and alarm."""
    out = []
    for chart_id in sorted(charts):
        if chart_id.startswith("disk_space."):
            used, avail = value(charts, chart_id, "used"), value(charts, chart_id, "avail")
            if used is not None and avail is not None and used + avail > 0:
                mount = (charts[chart_id].get("family") or chart_id.removeprefix("disk_space."))
                out.append({"kind": "disk", "name": mount, "value": round(100 * used / (used + avail), 1)})
    for stamp in cfg.stamps:
        age = value(charts, stamp.chart, stamp.dimension)
        if age is not None:
            out.append({"kind": "stamp", "name": stamp.name, "value": round(age / 60, 1),
                        "limit_value": stamp.max_age_minutes})
    for check in cfg.http:
        answered = value(charts, check.chart, check.dimension)
        if answered is not None:
            out.append({"kind": "http", "name": check.name, "value": 1.0 if answered >= 1 else 0.0})
    for name in sorted(alarms):
        alarm = alarms[name]
        if isinstance(alarm, dict) and alarm.get("status") in ("WARNING", "CRITICAL"):
            number = alarm.get("value")
            out.append({"kind": "alarm", "name": str(alarm.get("name") or name), "status": alarm["status"],
                        "value": float(number) if isinstance(number, (int, float)) and not isinstance(number, bool)
                        else None})
    return out


def read_node(reading: Reading, cfg: Config, opener: urllib.request.OpenerDirector, timeout: float) -> Reading:
    """The node's Netdata, read once more after a failure."""
    if not reading.peer.online:
        reading.netdata_error = "offline"
        return reading
    host = reading.peer.fqdn or reading.peer.node
    path = "/api/v1/allmetrics?" + urlencode({"format": "json", "filter": cfg.filter})
    error = ""
    for _ in range(2):
        try:
            alarms = (netdata(opener, host, "/api/v1/alarms", timeout) or {}).get("alarms") or {}
            charts = netdata(opener, host, path, timeout) or {}
        except (urllib.error.URLError, OSError, ValueError) as failure:
            error = str(getattr(failure, "reason", failure)) or type(failure).__name__
            continue
        reading.netdata_ok, reading.netdata_error = True, None
        reading.alarms = {k: {"status": v.get("status"), "value": v.get("value")} for k, v in alarms.items()
                          if isinstance(v, dict)}
        reading.checks = checks(charts, alarms, cfg)
        reading.metrics = {f"{c['kind']}:{c['name']}": c["value"] for c in reading.checks if c["kind"] != "alarm"}
        return reading
    reading.netdata_error = error or "no answer"
    return reading


def probe(found: dict, cfg: Config, opener: urllib.request.OpenerDirector, timeout: float) -> list[Reading]:
    readings = []
    for peer in peers(found):
        mapped = watched(peer, cfg)
        if mapped:
            readings.append(read_node(Reading(peer, mapped[0], mapped[1]), cfg, opener, timeout))
    return readings


def rows(readings: list[Reading], name: str, pass_id: str, at: datetime) -> tuple[list[dict], list[dict]]:
    """node_probes' and node_checks' rows (shared-infra's schemas/observability)."""
    when = at.isoformat()
    probes, found = [], []
    for r in readings:
        probes.append({"probed_at": when, "pass": pass_id, "tailnet": name, "node": r.peer.node,
                       "fqdn": r.peer.fqdn, "tags": list(r.peer.tags), "tag": r.tag, "project": r.project,
                       "online": r.peer.online, "last_seen": r.peer.last_seen, "netdata_ok": r.netdata_ok,
                       "netdata_error": r.netdata_error, "metrics": json.dumps(r.metrics, sort_keys=True),
                       "alarms": json.dumps(r.alarms, sort_keys=True), "paging_ok": r.paging_ok})
        for c in r.checks:
            found.append({"probed_at": when, "pass": pass_id, "node": r.peer.node, "tag": r.tag,
                          "project": r.project, "kind": c["kind"], "name": c["name"], "value": c.get("value"),
                          "limit_value": c.get("limit_value"), "status": c.get("status")})
    return probes, found


def insert(token: str, dataset: tuple[str, str], table: str, entries: list[dict], key: Callable[[dict], str],
           timeout: float) -> None:
    """Append the rows (tabledata.insertAll); each row's insertId makes a resend one row.
    BigQuery answers 200 with insertErrors for rows it refused, so the answer is read."""
    if not entries:
        return
    base = os.environ.get(BIGQUERY_API, "").rstrip("/")
    url = (f"{base}/projects/{quote(dataset[0])}/datasets/{quote(dataset[1])}/tables/{quote(table)}/insertAll"
           if base else INSERT_ALL.format(quote(dataset[0]), quote(dataset[1]), quote(table)))
    body = json.dumps({"skipInvalidRows": False, "ignoreUnknownValues": False,
                       "rows": [{"insertId": key(e), "json": e} for e in entries]}).encode()
    answer = _post(url, token, body, timeout)
    errors = answer.get("insertErrors") or []
    if errors:
        reasons = sorted({e.get("reason", "?") for entry in errors for e in entry.get("errors", [])})
        raise OSError(f"BigQuery refused {len(errors)} of {len(entries)} {table} rows: "
                      f"{', '.join(reasons) or 'no reason given'}")


def beats(project_id: str, readings: list[Reading], at: datetime, *, recorded: bool = True) -> list[dict]:
    """The heartbeat's points: each node's that passed its paging checks, and the probe's
    own only when the pass was recorded. A recording failure (a BigQuery outage) then
    pages once, as the probe's silence, not once per node as well."""
    def series(project: str, sender: str) -> dict:
        # The label is the project as call logs name it (schryer_eu), which is what
        # shared-infra's absence policy for the SLA service schryer-eu filters on.
        labels = {"project": project.replace("-", "_"), "sender": sender, "instance": sender}
        return {"metric": {"type": HEARTBEAT, "labels": labels},
                "resource": {"type": "global", "labels": {"project_id": project_id}},
                "points": [{"interval": {"endTime": at.isoformat().replace("+00:00", "Z")},
                            "value": {"int64Value": "1"}}]}

    out = [series("observability", SELF)] if recorded else []
    out += [series(r.project, r.peer.node) for r in readings if r.paging_ok and r.project]
    return out


def beat(token: str, project_id: str, points: list[dict], timeout: float) -> None:
    base = os.environ.get(MONITORING_API, "").rstrip("/")
    url = f"{base}/projects/{quote(project_id)}/timeSeries" if base else TIME_SERIES.format(quote(project_id))
    # Cloud Monitoring takes at most 200 series a request; a pass has a handful.
    _post(url, token, json.dumps({"timeSeries": points}).encode(), timeout)


def _post(url: str, token: str, body: bytes, timeout: float) -> dict:
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


def fetched_token(url: str, timeout: float) -> Callable[[], str]:
    def token() -> str:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as answer:
            found = json.loads(answer.read() or b"{}").get("access_token")
        if not isinstance(found, str) or not found:
            raise OSError("the token server gave no access token")
        return found

    return token


def google_token(path: str, scope: str = SCOPE) -> Callable[[], str]:
    """A Google token for the node probe: its pod's projected token, traded through
    Workload Identity for the account the credential at `path` names (no key):
    observability-node-probe's for BigQuery, sustenaut-heartbeat's for the heartbeat."""
    if os.environ.get(TOKEN_API):
        return fetched_token(os.environ[TOKEN_API], 10.0)
    from integrations.calls import Caller  # noqa: PLC0415 - the deployed probe's dependency
    from integrations.ingest.google_token import google_token as token  # noqa: PLC0415

    from observability.cli import credential  # noqa: PLC0415

    return token(Caller("Sustenaut/observability", SELF), credential(path), scope=scope)


def one_pass(cfg: Config, args: argparse.Namespace, token: Callable[[], str],
             beat_token: Callable[[], str] | None = None) -> int:
    """One pass: status, every node's Netdata, the rows, the beats. 1 when it recorded nothing."""
    at = datetime.now(timezone.utc)
    pass_id = f"{at.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    try:
        found = status(os.environ.get(SOCKET, DEFAULT_SOCKET), args.timeout)
    except (OSError, ValueError) as error:
        print(f"nodes: the tailnet status could not be read: {error}", file=sys.stderr)
        return 1
    proxy = os.environ.get(PROXY, DEFAULT_PROXY)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy}))
    readings = probe(found, cfg, opener, args.timeout)
    for r in readings:
        state = "ok" if r.paging_ok else ("offline" if not r.peer.online else (r.netdata_error or "failing checks"))
        print(f"{state}\t{r.tag}/{r.peer.node}\t{len(r.checks)} checks")
    dataset = os.environ.get(DATASET, "")
    parts = dataset.split(".")
    if len(parts) != 2 or not all(parts):
        print(f"nodes: {DATASET} is project.dataset, not {dataset!r}", file=sys.stderr)
        return 2
    probes, found_checks = rows(readings, tailnet(found), pass_id, at)
    try:
        bearer = token()
    except (urllib.error.URLError, OSError, ValueError) as error:
        print(f"nodes: no Google token: {error}", file=sys.stderr)
        return 1
    recorded = True
    try:
        insert(bearer, (parts[0], parts[1]), "node_probes", probes, lambda e: f"{e['pass']}/{e['node']}", args.timeout)
        insert(bearer, (parts[0], parts[1]), "node_checks", found_checks,
               lambda e: f"{e['pass']}/{e['node']}/{e['kind']}/{e['name']}", args.timeout)
        print(f"nodes: recorded {len(probes)} nodes and {len(found_checks)} checks in {dataset}")
    except (urllib.error.URLError, OSError, ValueError) as error:
        # The nodes that passed still beat; only the probe's own beat is held back.
        print(f"nodes: recording to {dataset} failed: {error}", file=sys.stderr)
        recorded = False
    metric_project = os.environ.get(METRIC_PROJECT) or parts[0]
    points = beats(metric_project, readings, at, recorded=recorded)
    if points:
        try:
            beat(beat_token() if beat_token else bearer, metric_project, points, args.timeout)
        except (urllib.error.URLError, OSError, ValueError) as error:
            # A missed beat is what the SLA block alerts on.
            print(f"nodes: the heartbeat could not be written: {error}", file=sys.stderr)
            return 1
    return 0 if recorded else 1


def main(argv: list[str] | None = None, *, token: Callable[[], str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="observability.nodes", description=__doc__.split("\n\n")[0])
    parser.add_argument("--timeout", type=float, default=10.0, help="seconds to wait for an answer (default 10)")
    parser.add_argument("--once", action="store_true", help="one pass, then exit (default: every five minutes)")
    args = parser.parse_args(argv)
    try:
        cfg = config(os.environ.get(CONFIG, ""))
        given = token or google_token(os.environ.get(GOOGLE_FILE, ""))
        beat_given = token or google_token(os.environ.get(HEARTBEAT_FILE, ""), HEARTBEAT_SCOPE)
    except ValueError as error:
        print(f"nodes: {error}", file=sys.stderr)
        return 2
    if args.once:
        return one_pass(cfg, args, given, beat_given)
    # The pod's first process gets no signal it doesn't ask for: without this it is waited for, then killed.
    # A pass under way ends first, so its checks are recorded with its nodes.
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    while not stop.is_set():
        started = time.monotonic()
        if one_pass(cfg, args, given, beat_given) == 2:
            return 2
        stop.wait(max(0.0, EVERY_SECONDS - (time.monotonic() - started)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
