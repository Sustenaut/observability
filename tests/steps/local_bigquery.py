"""Runs a fact's BigQuery SQL on fixture rows, locally: sqlglot turns it into
DuckDB's dialect, and DuckDB runs it on tables built from tests/schemas. CI
then needs no BigQuery and no secret. A name BigQuery reserves and DuckDB does
not, such as `at`, is refused first, as BigQuery would (`reserved`)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.dialects.bigquery import BigQuery

HERE = Path(__file__).resolve().parent.parent
DAY = "2026-11-01"
TYPES = {"STRING": "VARCHAR", "INTEGER": "BIGINT", "BOOLEAN": "BOOLEAN", "TIMESTAMP": "TIMESTAMP", "FLOAT": "DOUBLE",
         "JSON": "VARCHAR"}


def reserved(bigquery_sql: str) -> list[str]:
    """The words BigQuery reserves that the SQL uses as bare names: it takes one
    only in backquotes, or after a dot."""
    names = (i for tree in sqlglot.parse(bigquery_sql, read="bigquery") if tree for i in tree.find_all(exp.Identifier))
    return sorted({i.name for i in names if not i.quoted and i.name.lower() in BigQuery.Generator.RESERVED_KEYWORDS
                   and not after_dot(i)})


def after_dot(name: exp.Identifier) -> bool:
    parent = name.parent
    return (isinstance(parent, exp.Column) and name.arg_key == "this" and bool(parent.table)) or (
        isinstance(parent, exp.Dot) and name.arg_key == "expression")


def column(c: dict) -> str:
    return f'"{c["name"]}" {TYPES[c["type"]]}{"[]" if c.get("mode") == "REPEATED" else ""}'


def schema(table: str) -> list[dict]:
    return json.loads((HERE / "schemas" / f"{table}.json").read_text())


def moment(clock: str) -> datetime:
    """A time of the fixtures' day, such as 10:00:30, or of the day it names itself."""
    return datetime.fromisoformat(clock if "T" in clock else f"{DAY}T{clock}")


def complete(table: str, row: dict, n: int) -> dict:
    """A fixture row with the columns it leaves out filled in."""
    row = dict(row)
    row["at"] = moment(row["at"])
    if table == "status":
        row.setdefault("kind", "sender")
        row.setdefault("version", "1")
        row.setdefault("cycle_end", row["at"])
        row.setdefault("cycle_start", row["at"] - timedelta(minutes=2))
    else:
        row.setdefault("repo", "example/repo")
        row.setdefault("request_id", f"r{n}")
        row.setdefault("status", 200 if row.get("outcome", "ok") == "ok" else None)
        row.setdefault("outcome", "ok")
        for column in ("retries", "bytes_in", "bytes_out"):
            row.setdefault(column, 0)
        row.setdefault("mode", "required")
        row.setdefault("route", "routed")
    return row


class Warehouse:
    """The call log datasets, in memory."""

    def __init__(self) -> None:
        self.db = duckdb.connect()
        self.db.execute("SET TimeZone = 'UTC'")
        self.made: set[str] = set()
        # The convergence engine's table is always there, as Terraform makes it, if empty.
        self.need_states([])
        # And the platform's pubrules checks, likewise.
        self.pubrules_checks([])
        # And the nightly link checks of docs.
        self.doc_link_checks([])
        # And the uptime probe's rows.
        self.uptime_probes([])
        self.incidents([])
        # And the engine's fleet runs.
        self.fleet_runs([])
        # And the node probe's.
        self.node_probes([])
        self.node_checks([])

    def load(self, dataset: str, fixture: str) -> None:
        self.hold(dataset, json.loads((HERE / "fixtures" / f"{fixture}.json").read_text()), fixture)

    def hold(self, dataset: str, rows: dict, fixture: str = "the rows") -> None:
        """The dataset, holding these rows of its tables as a fixture writes them."""
        if dataset not in self.made:
            self.db.execute(f"CREATE SCHEMA {dataset}")
            for table in ("status", "calls"):
                columns = ", ".join(f'"{c["name"]}" {TYPES[c["type"]]}' for c in schema(table))
                self.db.execute(f"CREATE TABLE {dataset}.{table} ({columns})")
            self.made.add(dataset)
        for table in ("status", "calls"):
            names = [c["name"] for c in schema(table)]
            expanded = [dict(r) for r in rows.get(table, []) for _ in range(r.pop("repeat", 1) if "repeat" in r else 1)]
            for n, row in enumerate(expanded):
                full = complete(table, row, n)
                unknown = set(full) - set(names)
                assert not unknown, f"{fixture}: {table} has no column {', '.join(sorted(unknown))}"
                values = [full.get(name) for name in names]
                self.db.execute(f"INSERT INTO {dataset}.{table} VALUES ({', '.join('?' * len(names))})", values)

    def _observability(self) -> None:
        if "observability" not in self.made:
            self.db.execute("CREATE SCHEMA observability")
            self.made.add("observability")

    def signals(self, rows: list[dict]) -> None:
        """observability.signals, holding these rows."""
        self._observability()
        if "observability.signals" not in self.made:
            self.db.execute("CREATE TABLE observability.signals (rule_id VARCHAR, rule_version VARCHAR, subject VARCHAR,"
                            " severity VARCHAR, started_at TIMESTAMP, ended_at TIMESTAMP, evidence JSON,"
                            " emitted_at TIMESTAMP)")
            self.made.add("observability.signals")
        for row in rows:
            self.db.execute("INSERT INTO observability.signals VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            [row["rule_id"], row.get("rule_version", "1"), row["subject"], row.get("severity", "warning"),
                             moment(row["started_at"]), moment(row["ended_at"]) if row.get("ended_at") else None,
                             json.dumps(row.get("evidence", {})), moment(row["started_at"])])

    def need_states(self, rows: list[dict]) -> None:
        """convergence.need_states, holding these rows: a walk's time as the fixtures' clock."""
        if "convergence" not in self.made:
            self.db.execute("CREATE SCHEMA convergence")
            columns = ", ".join(f'"{c["name"]}" {TYPES[c["type"]]}' for c in schema("need_states"))
            self.db.execute(f"CREATE TABLE convergence.need_states ({columns})")
            self.made.add("convergence")
        names = [c["name"] for c in schema("need_states")]
        for row in rows:
            at = moment(row["walk"])
            full = {"observed_at": at, "unit": row["repository"].split("/")[1], "type": row["need"].split(":")[0],
                    "name": row["need"].split(":", 1)[1], "grade": "auto", "walked_from": "plane",
                    "walk_started_at": at, **{k: v for k, v in row.items() if k != "walk"}}
            self.db.execute(f"INSERT INTO convergence.need_states VALUES ({', '.join('?' * len(names))})",
                            [full[n] for n in names])

    def fleet_runs(self, rows: list[dict]) -> None:
        """convergence.fleet_runs, holding these rows: `at` and `slot` as the fixtures' clock, a slot
        of "+1 02:41" the next day's."""
        self.need_states([])  # the convergence schema
        if "convergence.fleet_runs" not in self.made:
            columns = ", ".join(f'"{c["name"]}" {TYPES[c["type"]]}' for c in schema("fleet_runs"))
            self.db.execute(f"CREATE TABLE convergence.fleet_runs ({columns})")
            self.made.add("convergence.fleet_runs")
        names = [c["name"] for c in schema("fleet_runs")]
        for row in rows:
            slot = row.get("slot", "")
            full = {"observed_at": moment(row["at"]), "workflow": "Sustenaut/release-controlplane/.github/workflows/x.yml",
                    "state_repository": "Sustenaut/release-state", "state_commit": "c" * 40,
                    "slot": (moment(slot[3:]) + timedelta(days=1) if slot.startswith("+1 ") else moment(slot))
                    if slot else None,
                    "late_after_minutes": 60, "start_kind": "", "state": "", "why": "", "github_run": 0,
                    "by": "ops@example.com" if row.get("start_kind") == "person" else "schedule",
                    **{k: (int(v) if k in ("late_after_minutes", "github_run") else v)
                       for k, v in row.items() if k not in ("at", "slot") and v != ""}}
            self.db.execute(f"INSERT INTO convergence.fleet_runs VALUES ({', '.join('?' * len(names))})",
                            [full[n] for n in names])

    def pubrules_checks(self, rows: list[dict]) -> None:
        """platform.pubrules_checks, holding these rows: a night's check time as the fixtures' clock."""
        if "platform" not in self.made:
            self.db.execute("CREATE SCHEMA platform")
            columns = ", ".join(f'"{c["name"]}" {TYPES[c["type"]]}' for c in schema("pubrules_checks"))
            self.db.execute(f"CREATE TABLE platform.pubrules_checks ({columns})")
            self.made.add("platform")
        names = [c["name"] for c in schema("pubrules_checks")]
        for row in rows:
            at = moment(row["night"])
            full = {"observed_at": at, "pinned": "", "latest": "", "main_commit": "", "run_url": "", "fix": "",
                    "run_started_at": at, **{k: v for k, v in row.items() if k != "night"}}
            self.db.execute(f"INSERT INTO platform.pubrules_checks VALUES ({', '.join('?' * len(names))})",
                            [full[n] for n in names])

    def doc_link_checks(self, rows: list[dict]) -> None:
        """platform.doc_link_checks, holding these rows: a night's check time as the fixtures' clock."""
        self.pubrules_checks([])  # the platform schema
        if "platform.doc_link_checks" not in self.made:
            columns = ", ".join(f'"{c["name"]}" {TYPES[c["type"]]}' for c in schema("doc_link_checks"))
            self.db.execute(f"CREATE TABLE platform.doc_link_checks ({columns})")
            self.made.add("platform.doc_link_checks")
        names = [c["name"] for c in schema("doc_link_checks")]
        for row in rows:
            full = {"observed_at": moment(row["night"]), "repository": "Sustenaut/docs", "checker": "links",
                    "version": "pubint 0.23.5", "advisory": True, "findings": "", "notes": "", "pubdoc": "0.8.0",
                    "run_url": "", **{k: v for k, v in row.items() if k != "night"}}
            self.db.execute(f"INSERT INTO platform.doc_link_checks VALUES ({', '.join('?' * len(names))})",
                            [full[n] for n in names])

    def incidents(self, rows: list[dict]) -> None:
        """observability.incidents_view, holding these rows: their times as the fixtures' clock."""
        self._observability()
        if "observability.incidents_view" not in self.made:
            columns = ", ".join(f'"{c["name"]}" {TYPES[c["type"]]}' for c in schema("incidents_view"))
            self.db.execute(f"CREATE TABLE observability.incidents_view ({columns})")
            self.made.add("observability.incidents_view")
        names = [c["name"] for c in schema("incidents_view")]
        for row in rows:
            full = {"policy_name": f"projects/p/alertPolicies/{row['incident']}", "summary": "s", "severity": "CRITICAL",
                    "condition_name": "c", "url": f"https://console.example/{row['incident']}", "tier": "tight",
                    "started_at": moment(row["started"]), "ended_at": None, "incident_id": row["incident"],
                    "publish_time": moment(row["at"]),
                    **{k: v for k, v in row.items() if k not in ("at", "started", "incident") and v != ""}}
            self.db.execute(f"INSERT INTO observability.incidents_view VALUES ({', '.join('?' * len(names))})",
                            [full[n] for n in names])

    def uptime_probes(self, rows: list[dict]) -> None:
        """observability.uptime_probes, holding these rows: a probe's time as the fixtures' clock."""
        self._observability()
        if "observability.uptime_probes" not in self.made:
            columns = ", ".join(f'"{c["name"]}" {TYPES[c["type"]]}' for c in schema("uptime_probes"))
            self.db.execute(f"CREATE TABLE observability.uptime_probes ({columns})")
            self.made.add("observability.uptime_probes")
        names = [c["name"] for c in schema("uptime_probes")]
        for n, row in enumerate(rows):
            up = row["up"] == "true"
            full = {"probed_at": moment(row["at"]), "execution": f"run-{n}", "url": f"https://{row['target']}.test/healthz",
                    "status": 200 if up else 503, "expect_status": 200, "detail": "HTTP 200" if up else "HTTP 503, not 200",
                    "attempts": 1 if up else 2, "elapsed_ms": 40, **{k: v for k, v in row.items() if k not in ("at", "up")},
                    "up": up}
            self.db.execute(f"INSERT INTO observability.uptime_probes VALUES ({', '.join('?' * len(names))})",
                            [full[n] for n in names])

    def _table(self, table: str) -> list[str]:
        """observability.<table>, made from tests/schemas once; its column names."""
        self._observability()
        if f"observability.{table}" not in self.made:
            self.db.execute(f"CREATE TABLE observability.{table} ({', '.join(column(c) for c in schema(table))})")
            self.made.add(f"observability.{table}")
        return [c["name"] for c in schema(table)]

    def node_probes(self, rows: list[dict]) -> None:
        """observability.node_probes, holding these rows: a pass's time as the fixtures' clock."""
        names = self._table("node_probes")
        for n, row in enumerate(rows):
            online, read = row.get("online", "true") == "true", row.get("netdata_ok", "true") == "true"
            full = {"probed_at": moment(row["at"]), "pass": f"pass-{row['at']}", "tailnet": "example.github",
                    "fqdn": f"{row['node']}.example.tailnet.test", "tags": [row.get("tag", "schryer-eu")],
                    "tag": "schryer-eu", "project": "schryer-eu", "last_seen": None, "netdata_error": None,
                    "metrics": "{}", "alarms": "{}",
                    **{k: v for k, v in row.items() if k not in ("at", "online", "netdata_ok")},
                    "online": online, "netdata_ok": read, "paging_ok": online and read}
            self.db.execute(f"INSERT INTO observability.node_probes VALUES ({', '.join('?' * len(names))})",
                            [full[c] for c in names])

    def node_checks(self, rows: list[dict]) -> None:
        """observability.node_checks, holding these rows: a pass's time as the fixtures' clock."""
        names = self._table("node_checks")
        for row in rows:
            full = {"probed_at": moment(row["at"]), "pass": f"pass-{row['at']}", "tag": "schryer-eu",
                    "project": "schryer-eu", "value": None, "limit_value": None, "status": None,
                    **{k: v for k, v in row.items() if k != "at"}}
            for number in ("value", "limit_value"):
                full[number] = float(full[number]) if full[number] not in (None, "") else None
            self.db.execute(f"INSERT INTO observability.node_checks VALUES ({', '.join('?' * len(names))})",
                            [full[c] for c in names])

    def typed(self, bigquery_sql: str) -> tuple[list[tuple[str, str]], list[tuple]]:
        """Each column's name and DuckDB type, and the rows."""
        words = reserved(bigquery_sql)
        if words:
            raise ValueError(f"BigQuery reserves {', '.join(words)}: rename it, or write it in backquotes")
        local = sqlglot.transpile(bigquery_sql, read="bigquery", write="duckdb")[0]
        cursor = self.db.execute(local)
        return [(d[0], str(d[1])) for d in cursor.description], cursor.fetchall()

    def run(self, bigquery_sql: str) -> list[dict]:
        columns, rows = self.typed(bigquery_sql)
        return [dict(zip([c[0] for c in columns], row)) for row in rows]
