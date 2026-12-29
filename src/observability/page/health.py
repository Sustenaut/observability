"""What the console's Health pages show: what is wrong now, by service, since when, what brings
it back, and whether that can be known at all.

    health = Health(read, rules, services, trend, clock)  # read: Answers (reading, Kept)
    health.now()                             # GET /console/health
    health.service("example")                # GET /console/health/services/example
    health.chart("drops", started, "a/b")    # GET /console/health/chart?rule=drops&...

One read serves everyone for a minute, whoever looks and at what: BigQuery's signals of the last
30 days with those waiting in storage's inbox laid over them, the inbox read first, so a signal
loaded in between is seen twice and never missed. A part that doesn't answer is named in
`unanswered`, and then `sure` is false: an empty list means that nothing is wrong only when
`sure` is true. What the notifier told Slack is read with them, and is no part of that: when it
can't be read, only that is unknown.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Generic, Protocol, TypeVar

from observability import facts, links, told
from observability.evaluate import Signal, iso
from observability.page.queries import span
from observability.rules import SEVERITIES, Rule
from observability.services import Place, Service, place
from observability.store import Run, still_open

# Signals that began or ended in the last 30 days, each as often as it was written.
SIGNALS = """\
SELECT rule_id, rule_version, subject, severity, started_at, ended_at, TO_JSON_STRING(evidence) AS evidence, emitted_at
FROM observability.signals
WHERE started_at >= TIMESTAMP_SUB({{now}}, INTERVAL 30 DAY) OR ended_at >= TIMESTAMP_SUB({{now}}, INTERVAL 30 DAY)
"""
KEEP = timedelta(minutes=1)
# An answer with a part missing is asked for again sooner.
RETRY = timedelta(seconds=10)
# The rules run every two minutes and say so every five (store.AGAIN): older is not running.
FRESH = timedelta(minutes=10)
RECENT = timedelta(days=1)


# What pages a phone through iLert, set in Cloud Monitoring: its own critical incidents.
PAGED = {"sla_incident"}


NAMES = {"bigquery": "BigQuery", "storage": "Storage"}


class Unanswered(Exception):
    """What was asked for isn't there, and may be in the part that didn't answer."""

    def __init__(self, parts: tuple[str, ...]):
        super().__init__(f"{' and '.join(NAMES[p] for p in parts)} didn't answer, so this can't be known now. "
                         "Try again in a moment.")


@dataclass(frozen=True)
class Answers:
    """One read of both: every signal once, and how the rules last ran."""

    at: datetime
    opened: list[Signal] = field(default_factory=list)
    ended: list[Signal] = field(default_factory=list)
    run: Run | None = None
    unanswered: tuple[str, ...] = ()
    told: told.Found | None = None  # by the notifier, to Slack; None when it can't be read


def _loaded(rows: list[dict[str, Any]]) -> list[Signal]:
    return [Signal(r["rule_id"], r["rule_version"], r["subject"], r["severity"], _utc(r["started_at"]),
                   _utc(r["ended_at"]) if r["ended_at"] else None,
                   json.loads(r["evidence"]) if isinstance(r["evidence"], str) else dict(r["evidence"] or {}),
                   _utc(r["emitted_at"])) for r in rows]


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def reading(query: Callable[[str], list[dict[str, Any]]], pending: Callable[[], list[Signal]],
            latest: Callable[[], tuple[Run | None, Any]], posted: Callable[[], told.Found],
            clock: Callable[[], datetime]) -> Callable[[], Answers]:
    """What Health reads with: `query` BigQuery, `pending` the inbox, `latest` the last run and
    `posted` what the notifier told Slack."""
    def read() -> Answers:
        now, missing = clock(), []
        waiting: list[Signal] = []
        run, rows = None, []
        try:
            waiting = pending()
            run = latest()[0]
        except Exception:  # noqa: BLE001 - whatever stopped it, the answer says storage is missing
            missing.append("storage")
        try:
            rows = _loaded(query(SIGNALS.replace("{{now}}", facts.timestamp(now))))
        except Exception:  # noqa: BLE001 - and here BigQuery
            missing.append("bigquery")
        try:
            dealt = posted()
        except Exception:  # noqa: BLE001 - or its file is another version's
            dealt = None
        ended = {(s.key, s.started_at): s for s in rows + waiting if s.ended_at}
        def lasts(signal: Signal) -> bool:
            return (signal.key, signal.started_at) not in ended

        # Before, so an old start never hides a newer one of the same; and after, for the inbox's own.
        opened = [s for s in still_open([s for s in rows if not s.ended_at and lasts(s)], waiting) if lasts(s)]
        return Answers(now, opened, sorted(ended.values(), key=lambda s: s.ended_at or now, reverse=True), run,
                       tuple(missing), dealt)
    return read


class Read(Protocol):
    """What was read, and which parts didn't answer."""

    @property
    def unanswered(self) -> tuple[str, ...]: ...


R = TypeVar("R", bound=Read)


class Kept(Generic[R]):
    """One answer for everyone who asks within a minute, and one question at a time."""

    def __init__(self, read: Callable[[], R], clock: Callable[[], datetime]):
        self._read, self._clock = read, clock
        self._lock = threading.Lock()
        self._answers: R | None = None
        self._until: datetime | None = None

    def __call__(self) -> R:
        with self._lock:
            if self._answers is None or self._until is None or self._clock() >= self._until:
                self._answers = self._read()
                self._until = self._clock() + (RETRY if self._answers.unanswered else KEEP)
            return self._answers


class Health:
    def __init__(self, read: Callable[[], Answers], rules: dict[str, Rule], services: dict[str, Service],
                 trend: Callable[[Rule, str, datetime, datetime], list[dict[str, Any]]],
                 clock: Callable[[], datetime]):
        self.read, self.rules, self.services, self.trend, self.clock = read, rules, services, trend, clock

    def now(self) -> dict[str, Any]:
        """Every service with a signal open, the worst first, and what ended in the last day."""
        answers = self.read()
        cards: dict[Place, list[Signal]] = {}
        watching = []
        for signal in answers.opened:
            if self._watching(signal):
                watching.append(signal)
            else:
                cards.setdefault(self._place(signal), []).append(signal)
        return {**self._known(answers),
                "services": sorted((self._card(where, signals, answers) for where, signals in cards.items()),
                                   key=lambda c: (SEVERITIES.index(c["severity"]), c["since"], c["name"])),
                "watching": [self._signal(s, answers) for s in _worst_first(watching)],
                "ended": [self._signal(s, answers) for s in answers.ended if s.ended_at and s.ended_at >= answers.at - RECENT]}

    def service(self, name: str) -> dict[str, Any] | None:
        """One service: what is open there, the watching's own problems too when it does part of that,
        and what ended in the last 30 days. None for a name
        that is no service and that no signal is about; `Unanswered` when that can't be known."""
        answers = self.read()
        opened = [s for s in answers.opened if self._place(s).name == name]
        ended = [s for s in answers.ended if self._place(s).name == name]
        known = self.services.get(name)
        if known is None and not opened and not ended:
            if answers.unanswered:
                raise Unanswered(answers.unanswered)
            return None
        where = Place(name, known.repository, True) if known else self._place((opened + ended)[0])
        return {**self._known(answers), "name": where.name, "repository": where.repository, "service": where.service,
                "open": [self._signal(s, answers) for s in _worst_first(opened)],
                "ended": [self._signal(s, answers) for s in ended]}

    def chart(self, rule_id: str, started: datetime, subject: str) -> dict[str, Any] | None:
        """What the rule measures, around one signal of the last 30 days, against where it says
        that something is wrong. None for no such signal, or a rule that measures nothing."""
        rule, answers = self.rules.get(rule_id), self.read()
        found = [s for s in answers.opened + answers.ended if (s.key, s.started_at) == ((rule_id, subject), started)]
        if rule is None or rule.trend is None:
            return None
        if not found:
            if answers.unanswered:
                raise Unanswered(answers.unanswered)
            return None
        since, until = span(started, found[0].ended_at, self.clock())
        return {"label": rule.trend.label, "threshold": rule.threshold, "since": iso(since), "until": iso(until),
                "points": [{"at": iso(_utc(r["bucket"])), "value": float(r["value"])}
                           for r in self.trend(rule, subject, since, until) if r["value"] is not None]}

    def _known(self, answers: Answers) -> dict[str, Any]:
        """When this was read and what it can't say: `sure` when both answered, the rules ran
        lately and all of them worked, and nothing is wrong with the watching itself."""
        run = answers.run
        failed = [{"rule": rule, "summary": self._summary(rule), "since": iso(f.since), "why": f.why}
                  for rule, f in sorted(run.failed.items())] if run else []
        lately = run is not None and self.clock() - run.at < FRESH
        return {"at": iso(answers.at), "unanswered": list(answers.unanswered),
                "ran": iso(run.at) if run else None, "lately": lately, "failed": failed, "told": answers.told is not None,
                "sure": lately and not failed and not answers.unanswered
                and not any(self._watching(s) for s in answers.opened)}

    def _summary(self, rule: str) -> str:
        return self.rules[rule].summary if rule in self.rules else ""

    def _watching(self, signal: Signal) -> bool:
        rule = self.rules.get(signal.rule_id)
        return rule is not None and rule.about == "watching"

    def _place(self, signal: Signal) -> Place:
        rule = self.rules.get(signal.rule_id)
        if rule is None:  # a rule taken out since: its signals ended with it
            return Place("/".join(signal.subject.split("/")[:2]))
        return place(rule.about, signal.subject, signal.evidence, self.services, rule.service)

    def _card(self, where: Place, signals: list[Signal], answers: Answers) -> dict[str, Any]:
        """Its severity and since when are the worst signals' alone: a warning a week old says
        nothing of how long the service has been down."""
        listed = _worst_first(signals)
        severity = listed[0].severity
        return {"name": where.name, "repository": where.repository, "service": where.service, "severity": severity,
                "since": iso(min(s.started_at for s in listed if s.severity == severity)),
                "signals": [self._signal(s, answers) for s in listed]}

    def _signal(self, signal: Signal, answers: Answers) -> dict[str, Any]:
        rule, where = self.rules.get(signal.rule_id), self._place(signal)
        return {"rule": signal.rule_id, "subject": signal.subject, "severity": signal.severity,
                "started": iso(signal.started_at), "key": links.started_key(signal.started_at), "ended": iso(signal.ended_at) if signal.ended_at else None,
                "title": rule.said(signal.subject, signal.evidence) if rule else signal.rule_id,
                "summary": rule.summary if rule else "", "restore": rule.restore if rule else "",
                "about": where.name, "repository": where.repository, "chart": bool(rule and rule.trend),
                "slack": told.slack(signal, answers.told, answers.at), "phone": signal.rule_id in PAGED,
                "evidence": signal.evidence}


def _worst_first(signals: list[Signal]) -> list[Signal]:
    return sorted(signals, key=lambda s: (SEVERITIES.index(s.severity), s.started_at, s.rule_id, s.subject))
