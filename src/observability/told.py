"""Whether Slack was told of a signal, from what the notifier (Sustenaut/notifier) keeps: a small
JSON file in storage's `notifier` tenant, named by the head `posted`.

    found = Told(storage).latest()           # storage: that tenant's client
    slack(signal, found, now)                # {"began": {"state": "told", "at": ...}, "ended": None}

Its file holds what it dealt with, by rule, subject and start: when, and whether that was a post in
Slack or only remembered, for a signal no route posts. It forgets a signal a week after its end
was dealt with, and any 30 days after its start: only then does being absent say nothing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from observability.evaluate import Signal, iso

TENANT = "notifier"
HEAD = "posted"
# As long as the notifier remembers (its state.py).
ANY, ENDED = timedelta(days=30), timedelta(days=7)

Key = tuple[str, str, datetime]


@dataclass(frozen=True)
class Dealt:
    """When the notifier dealt with a start or an end, and whether it told Slack; None when an
    older version of it didn't say."""

    at: datetime
    slack: bool | None


Found = dict[Key, dict[str, Dealt]]


class Told:
    def __init__(self, storage):  # integrations.clients.storage.Storage
        self.storage = storage

    def latest(self) -> Found:
        """Every signal the notifier remembers; none before its first run. Raises when it can't be read."""
        from integrations.clients.storage import NotFound  # noqa: PLC0415

        try:
            data, _ = self.storage.get_head(HEAD)
        except NotFound:
            return {}
        found: Found = {}
        for name, said in json.loads(data)["signals"].items():
            rule, subject, started = json.loads(name)
            found[(rule, subject, datetime.fromisoformat(started))] = {
                what: Dealt(datetime.fromisoformat(said[what]), said.get("slack", {}).get(what))
                for what in ("open", "ended") if what in said}
        return found


def slack(signal: Signal, found: Found | None, now: datetime) -> dict[str, Any]:
    """What Slack was told of the signal's start and of its end, None for an end that hasn't been.
    `state` is told (`at` says when), left_out (no route posts it), not_told, or unknown."""
    dealt = found.get((*signal.key, signal.started_at)) if found is not None else None
    remembered = now - signal.started_at < ANY and (signal.ended_at is None or now - signal.ended_at < ENDED)

    def said(what: str) -> dict[str, Any]:
        one = dealt.get(what) if dealt else None
        if one is None:
            return {"state": "not_told" if found is not None and (dealt or remembered) else "unknown"}
        if one.slack is None:
            return {"state": "unknown"}
        return {"state": "told", "at": iso(one.at)} if one.slack else {"state": "left_out"}

    return {"began": said("open"), "ended": said("ended") if signal.ended_at else None}
