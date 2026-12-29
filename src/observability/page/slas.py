"""What the console's SLA page shows: how soon each service is expected back and how soon its
failure is noticed, whether it answers now, and its outages of the last 30 days.

    slas = Slas(query, services, clock)
    slas.all()                               # GET /console/health/slas

An outage is what Cloud Monitoring recorded as an incident of a site's uptime check. Incidents of
one service that overlap are one outage. A service has one such incident at a time, so one still
open when the next begins has ended, and only the word of it is missing: its `seconds` are null. It begins when Cloud Monitoring says so, which is after
the site stopped answering, so these are the recorded outages and not a measured uptime. When
BigQuery doesn't answer, `unanswered` says so and no service has any: none is then unknown, and
never "none".

An outage is held against the time the service is expected back in (`back`). It began before
Cloud Monitoring said so, by at most the time to notice it, so it lasted at least what was
recorded and at most that much more: it `met` the time when even the most is within it,
`missed` it when what was recorded alone is past it, and is `unknown` in between.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from observability import rules
from observability.evaluate import iso
from observability.page.queries import utc
from observability.services import Promise, Service, checked_at

DAYS = 30
# Further back than what is shown: an incident is found by its notifications, and one that is
# still open has had none since it began.
LOOKBACK = timedelta(days=2 * DAYS)
# The probe runs every five minutes: two missed runs, and what it said last is old.
PROBED = timedelta(minutes=15)

INCIDENTS = """\
SELECT service, incident_id, state, started_at, ended_at, publish_time
FROM {{fact:incidents}}
WHERE kind = 'uptime'
"""
PROBES = """\
SELECT target, url, up, detail, probed_at
FROM {{fact:uptime_probes}}
"""


@dataclass(frozen=True)
class Outage:
    started: datetime
    ended: datetime | None = None  # None while it lasts, or when nobody said that it ended
    by: datetime | None = None  # in the last case, when it had ended at the latest


@dataclass(frozen=True)
class Recorded:
    """One read: every outage by its service, and each address's newest answer to the probe."""

    at: datetime
    outages: dict[str, list[Outage]] = field(default_factory=dict)
    probes: list[dict[str, Any]] = field(default_factory=list)
    unanswered: tuple[str, ...] = ()


def outages(rows: list[dict[str, Any]]) -> dict[str, list[Outage]]:
    """Each service's outages, the newest first, from Cloud Monitoring's notifications."""
    newest: dict[str, dict[str, Any]] = {}
    for row in sorted(rows, key=lambda r: utc(r["publish_time"])):
        if row["state"] == "closed" or newest.get(row["incident_id"], {}).get("state") != "closed":
            newest[row["incident_id"]] = row  # an incident never opens again: a late "open" is an old one
    found: dict[str, list[Outage]] = {}
    for row in sorted(newest.values(), key=lambda r: utc(r["started_at"])):
        ended = utc(row["ended_at"] or row["publish_time"]) if row["state"] == "closed" else None
        its, one = found.setdefault(row["service"], []), Outage(utc(row["started_at"]), ended)
        last = its[-1] if its else None
        if last and last.ended is None:
            its[-1] = replace(last, by=one.started)
        elif last and last.ended and one.started <= last.ended:
            its.pop()
            one = Outage(last.started, max(last.ended, ended) if ended else None)
        its.append(one)
    return {service: its[::-1] for service, its in found.items()}


def reading(query: Callable[[str], list[dict[str, Any]]], clock: Callable[[], datetime]) -> Callable[[], Recorded]:
    def read() -> Recorded:
        now = clock()

        def asked(text: str, back: timedelta) -> list[dict[str, Any]]:
            return query(rules.render(text, int(back.total_seconds() // 60), [], [], now))

        try:
            found, probes = outages(asked(INCIDENTS, LOOKBACK)), asked(PROBES, PROBED)
        except Exception:  # noqa: BLE001 - whatever stopped it, the answer says BigQuery is missing
            return Recorded(now, unanswered=("bigquery",))
        last = {r["url"]: r for r in sorted(probes, key=lambda r: utc(r["probed_at"]))}
        return Recorded(now, found, list(last.values()))
    return read


class Slas:
    def __init__(self, read: Callable[[], Recorded], services: dict[str, Service]):
        self.read, self.services = read, services

    def all(self) -> dict[str, Any]:
        """Every service with an SLA, by name, and the sites that are probed and have none."""
        recorded = self.read()
        probed: dict[str, dict[str, Any]] = {}
        others = []
        for row in recorded.probes:
            service = checked_at(row["url"], self.services)
            if service:
                probed[service.name] = row
            else:
                others.append({"name": row["target"], "address": row["url"], "answer": _answer(row)})
        return {"at": iso(recorded.at), "days": DAYS, "unanswered": list(recorded.unanswered),
                "services": [self._one(s, recorded, probed.get(s.name)) for _, s in sorted(self.services.items())],
                "others": sorted(others, key=lambda o: o["name"])}

    def _one(self, service: Service, recorded: Recorded, probe: dict[str, Any] | None) -> dict[str, Any]:
        since = recorded.at - timedelta(days=DAYS)
        its = [o for o in recorded.outages.get(service.name, []) if (o.ended or o.by or recorded.at) > since]
        known = service.uptime is not None and not recorded.unanswered
        return {"name": service.name, "repository": service.repository, "address": service.address,
                "uptime": {**(_promised(service.uptime) or {}), "recovery": service.uptime.recovery}
                if service.uptime else None,
                "senders": [{"name": name, **(_promised(its) or {})} for name, its in sorted(service.senders.items())],
                "answer": _answer(probe) if probe else None,
                "outages": [{"started": iso(o.started), "ended": iso(o.ended) if o.ended else None,
                             "seconds": _seconds(o, since, recorded.at),
                             "back": _back(o, service.uptime, recorded.at)} for o in its] if known else None}


def _promised(promise: Promise | None) -> dict[str, Any] | None:
    return {"tier": promise.tier, "seconds": promise.seconds} if promise else None


def _answer(row: dict[str, Any]) -> dict[str, Any]:
    """What the probe got last: `up`, and in its words what came back."""
    return {"at": iso(utc(row["probed_at"])), "up": row["up"], "detail": row["detail"]}


def _back(outage: Outage, promise: Promise | None, now: datetime) -> str | None:
    """Whether the service was back in time, of the whole outage and not only of the days shown."""
    if promise is None or promise.recovery is None or promise.seconds is None:
        return None
    if outage.by:
        return "unknown"
    lasted = ((outage.ended or now) - outage.started).total_seconds()
    if lasted > promise.recovery:
        return "missed"
    return "met" if outage.ended and lasted + promise.seconds <= promise.recovery else "unknown"


def _seconds(outage: Outage, since: datetime, now: datetime) -> int | None:
    """How much of it lies in the days shown; None when nobody said that it ended."""
    if outage.by:
        return None
    return round(((outage.ended or now) - max(outage.started, since)).total_seconds())
