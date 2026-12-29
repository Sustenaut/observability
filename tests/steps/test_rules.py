"""Steps running each rule's SQL on fixture rows (local_bigquery.py)."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from observability import cli, facts, rules, senders, thresholds
from observability.config import Dataset

from .local_bigquery import DAY, Warehouse
from .shown import table

scenarios("../features/rules.feature")


@pytest.fixture
def warehouse() -> Warehouse:
    return Warehouse()


@pytest.fixture
def ran() -> dict:
    return {"datasets": [], "senders_text": "", "thresholds": ""}


@given(parsers.parse('the dataset "{dataset}" holds "{fixture}"'))
def holds(warehouse: Warehouse, ran: dict, dataset: str, fixture: str) -> None:
    warehouse.load(dataset, fixture)
    ran["datasets"].append(Dataset(dataset))


@given(parsers.parse('a fresh dataset "{dataset}" holding "{fixture}"'))
def fresh(warehouse: Warehouse, dataset: str, fixture: str) -> None:
    warehouse.load(dataset, fixture)


@given("the nightly checks found")
def checks_found(warehouse: Warehouse, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    warehouse.pubrules_checks([dict(zip(columns, row)) for row in rows])


@given("the nightly link checks found")
def link_checks_found(warehouse: Warehouse, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    warehouse.doc_link_checks([{c: v for c, v in zip(columns, row)} for row in rows])


@given("the uptime probe recorded")
def probes_recorded(warehouse: Warehouse, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    warehouse.uptime_probes([{c: v for c, v in zip(columns, row) if v} for row in rows])


@given("the node probe recorded")
def nodes_recorded(warehouse: Warehouse, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    warehouse.node_probes([{c: v for c, v in zip(columns, row) if v} for row in rows])


@given("the node probe checked")
def nodes_checked(warehouse: Warehouse, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    warehouse.node_checks([{c: v for c, v in zip(columns, row) if v} for row in rows])


@given("Cloud Monitoring sent the incidents")
def incidents_sent(warehouse: Warehouse, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    warehouse.incidents([dict(zip(columns, row)) for row in rows])


@given("the convergence engine's walks found")
def walks_found(warehouse: Warehouse, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    warehouse.need_states([dict(zip(columns, row)) for row in rows])


@given("the convergence engine said of its fleet runs")
def fleet_runs_said(warehouse: Warehouse, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    warehouse.fleet_runs([dict(zip(columns, row)) for row in rows])


@given(parsers.parse('the senders are "{text}"'))
def senders_are(ran: dict, text: str) -> None:
    ran["senders_text"] = text


@given(parsers.parse('the thresholds are "{text}"'))
def thresholds_are(ran: dict, text: str) -> None:
    ran["thresholds"] = text


def cell(column: str, text: str) -> object:
    """A cycle's value as a feature's table writes it."""
    if column in ("storage_ok", "inbox_more", "rejected_more"):
        return text == "true"
    return int(text) if text.isdigit() else text


@given(parsers.parse('the ingest pod\'s cycles for "{dataset}" were'))
def ingest_cycles(warehouse: Warehouse, dataset: str, datatable: list[list[str]]) -> None:
    columns, *rows = datatable
    warehouse.hold(dataset, {"status": [
        {"kind": "ingest", "sender": "ingest-0", **{c: cell(c, v) for c, v in zip(columns, row) if v}}
        for row in rows]})


@given(parsers.parse('the senders\' reports for "{dataset}" were'))
def sender_reports(warehouse: Warehouse, dataset: str, datatable: list[list[str]]) -> None:
    """Each instance's reports, every `every` minutes from `from` to `to`, at half past the minute."""
    columns, *rows = datatable
    out = []
    for row in rows:
        given_row = dict(zip(columns, row))
        start, end = (int(h) * 60 + int(m) for h, m in (given_row[k].split(":") for k in ("from", "to")))
        for minute in range(start, end + 1, int(given_row["every"])):
            out.append({"sender": given_row["sender"], "at": f"{minute // 60:02d}:{minute % 60:02d}:30",
                        "calls": 0, "drops": 0, "buffer_size": 0, "storage_failures": 0})
    warehouse.hold(dataset, {"status": out})


def moment(clock: str) -> datetime:
    return datetime.fromisoformat(f"{DAY}T{clock}:00").replace(tzinfo=timezone.utc)


def run(ctx, warehouse: Warehouse, ran: dict, rule: str, clock: str, datasets: list[Dataset]) -> None:
    def found() -> list[dict]:
        expected = senders.parse(ran["senders_text"], datasets)
        every = thresholds.effective(ran["thresholds"], rules.load())
        tiers = thresholds.tiers(ran["thresholds"])
        return table(warehouse.run(every[rule].sql(datasets, senders.always(expected), moment(clock),
                                                   senders.expected(expected, tiers),
                                                   senders.windows(expected, tiers, datasets),
                                                   senders.listed(expected))))

    ctx.attempt(found)


@when(parsers.parse('the rule "{rule}" runs at {clock} over "{dataset}"'))
def runs_over(ctx, warehouse: Warehouse, ran: dict, rule: str, clock: str, dataset: str) -> None:
    run(ctx, warehouse, ran, rule, clock, [Dataset(name) for name in dataset.split('" and "')])


@when(parsers.re(r'the rule "(?P<rule>[a-z_]+)" runs at (?P<clock>\d\d:\d\d)$'))
def runs(ctx, warehouse: Warehouse, ran: dict, rule: str, clock: str) -> None:
    run(ctx, warehouse, ran, rule, clock, ran["datasets"])


@when(parsers.parse('a rule file "{name}" reads "{text}"'))
def rule_file(ctx, name: str, text: str) -> None:
    read = yaml.safe_load(text)
    ctx.attempt(lambda: rules.parse(name, read))


@when(parsers.parse('the rule file "{name}" is rendered with the thresholds "{text}"'))
def rendered(ctx, name: str, text: str) -> None:
    rule = thresholds.apply({name: ctx.result}, {name: yaml.safe_load(text)})[name]
    now = moment("10:30")
    ctx.attempt(lambda: {"query": rule.sql([], [], now), "trend": rule.trend_sql([], 5, now),
                         "threshold": rule.threshold})


@when("the rules are listed")
def list_rules(ctx) -> None:
    ctx.attempt(lambda: sys.exit(cli.main(["rules"])))


@when(parsers.parse('the fact "{name}" is read at {clock}'))
def fact_read(ctx, warehouse: Warehouse, name: str, clock: str) -> None:
    ctx.rows = warehouse.run(facts.load()[name].union([], moment(clock) - timedelta(days=2)))


@then(parsers.parse('its rows have no column "{name}"'))
def no_column(ctx, name: str) -> None:
    assert ctx.rows and all(name not in row for row in ctx.rows), ctx.rows


@then(parsers.parse('no value of its rows is "{text}"'))
def no_value(ctx, text: str) -> None:
    assert all(text not in map(str, row.values()) for row in ctx.rows), ctx.rows


@when("the rules' titles are held against their columns")
def titles(ctx, warehouse: Warehouse) -> None:
    def missing() -> list[str]:
        out = []
        for rule in rules.load().values():
            columns = {name for name, _ in warehouse.typed(rule.sql([Dataset("calls_example")], [], moment("10:30")))[0]}
            columns |= set(rules.within(rule.about, "acme/thing/more"))
            out += [f"{rule.id}: {c}" for c in rules.TITLED.findall(rule.title) if c not in columns]
        return out

    ctx.attempt(lambda: "\n".join(missing()) or "every one is there")
