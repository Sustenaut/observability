"""Which service a signal is about, so a person sees one problem for each service and not one
for each rule.

The services are configuration: OBSERVABILITY_SERVICES, JSON that pubfleet derives from the
owner's SLA block:

    {"example": {"repository": "owner/example", "project": "example", "kind": "service",
                 "uptime": {"tier": "tight", "seconds": 600, "address": "https://example.test/healthz"},
                 "senders": {"app": {"tier": "tight", "seconds": 120}}}}

A rule's `about` says how its subjects are written (observability.rules.ABOUT), and `place`
reads them. What it can't place keeps its own name: it is never left out.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

VARIABLE = "OBSERVABILITY_SERVICES"


@dataclass(frozen=True)
class Service:
    name: str
    repository: str = ""  # OWNER/NAME; empty when no repository deploys it
    project: str = ""
    kind: str = "service"
    address: str = ""  # what its uptime is checked at; empty when it isn't
    senders: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Place:
    """What a signal is about: a service by its name, or whatever else the subject names,
    with the repository whose jobs can bring it back."""

    name: str
    repository: str = ""
    service: bool = False


def parse(text: str) -> dict[str, Service]:
    """The services, by name; none when the variable isn't set."""
    if not text.strip():
        return {}
    try:
        return {name: Service(name, given["repository"] or "", given["project"], given["kind"],
                              (given["uptime"] or {}).get("address") or "", frozenset(given["senders"]))
                for name, given in json.loads(text).items()}
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError(f"{VARIABLE} is not a list of services as pubfleet writes it") from None


def place(about: str, subject: str, evidence: dict[str, Any], services: dict[str, Service], named: str = "") -> Place:
    """What a signal is about, from its rule's `about`, its subject and its evidence. `named`
    is the service the rule's file names (observability.rules.NAMELESS)."""
    parts = subject.split("/")
    pair = "/".join(parts[:2])
    if about == "incident":
        about = "sender" if evidence.get("kind") == "heartbeat" else "service"
    if named:
        found, name = services.get(named), named
    elif about == "sender":
        found, name = _sender(parts, services), parts[0]
    elif about == "service":
        found, name = services.get(subject), subject
    elif about == "site":
        found, name = _site(str(evidence.get("url", "")), services), subject
    elif about == "node":
        found, name = _node(str(evidence.get("project", "")), services), pair.split(":")[0]
    else:  # repository, need, doc: OWNER/NAME first
        found, name = _only([s for s in services.values() if s.repository == pair]), pair
        return _placed(found) if found else Place(name, pair)
    return _placed(found) if found else Place(name)


def _placed(service: Service) -> Place:
    return Place(service.name, service.repository, True)


def _only(found: list[Service]) -> Service | None:
    return found[0] if len(found) == 1 else None


def _plain(name: str) -> str:
    """A project's or a service's name as a call log's dataset writes it."""
    return name.replace("-", "_")


def _sender(parts: list[str], services: dict[str, Service]) -> Service | None:
    """PROJECT/SENDER: the project is a service's own name (as Cloud Monitoring's incidents have
    it) or the one its services share. Among several it is the one that has the sender, then the
    one the project is named for; a sender no service lists belongs to the project's only one."""
    there = [s for s in services.values() if parts[0] in (_plain(s.name), _plain(s.project), s.project)]
    having = [s for s in there if len(parts) > 1 and parts[1] in s.senders]
    return _only(having) or _only([s for s in there if _plain(s.name) == _plain(parts[0])]) or _only(there)


def _site(url: str, services: dict[str, Service]) -> Service | None:
    """The service checked at this very address, or the only one checked at its host: the
    probe's own name for a site is not the service's."""
    host = urlsplit(url).hostname
    if not host:
        return None
    return (_only([s for s in services.values() if s.address == url])
            or _only([s for s in services.values() if urlsplit(s.address).hostname == host]))


def _node(project: str, services: dict[str, Service]) -> Service | None:
    return _only([s for s in services.values() if s.kind == "node" and s.project == project]) if project else None
