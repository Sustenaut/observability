"""Rules: what in the facts is worth a signal, as versioned YAML.

Each rule is one `.yaml` file here:

    id: sender_silent           # its file's name
    version: 1                  # up whenever what it finds could change
    severity: critical          # critical, warning or info
    title: What is wrong, in a few words, with {subject}, a column of its query, or
                                # {node}, {name} or {doc} from the subject, in place.
    summary: One sentence on what it finds.
    about: sender               # what its subjects are (ABOUT)
    restore: One or two sentences on what brings its subject back.
    lookback_minutes: 60        # how far back the facts it reads go
    query: |                    # BigQuery standard SQL over the facts
      SELECT ... AS subject, ...

A rule about `fleet` or `watching` also has `service: NAME`, the service of the SLA block that
does the work it is about, since its subjects don't say.

`title`, `about` and `restore` are for whoever reads a signal: what is wrong, which service it
is about, and what to do. They never change what the rule finds, so changing one needs no new version.

A query returns one row per subject in breach now; `subject` names it, and
every other column is the signal's evidence. It reads facts as
`{{fact:<id>}}`, every configured dataset's rows together from its
lookback on, and may use `{{now}}`, the moment evaluated, `{{projects}}`,
a table of the configured projects (`project`), `{{always_senders}}`,
a table of the senders expected to report all the time (`project`,
`sender_prefix`), `{{expected_senders}}`, the same with each one's `tier` and
`silent_minutes` (observability.senders: a string, so a query casts it), and
`{{project_windows}}`, each project's `silent_minutes` for the ingest pod's
reports (senders.windows), and `{{listed_senders}}`, every sender
OBSERVABILITY_SENDERS names, of any kind, on-demand too (`project`,
`sender_prefix`, `kind`), and `{{failing_rules}}`, the rules that failed in this run (`rule`,
`since`, `why`), which only the one evaluated last can know (LAST).

A rule may have `params`, its thresholds: each a name (lowercase letters and
underscores) and a number, its default. The query reads one as
`{{param:<name>}}`, which becomes the number:

    params:
      silent_minutes: 10
    query: |
      ... WHERE last_seen < TIMESTAMP_SUB({{now}},
                  INTERVAL CAST({{param:silent_minutes}} * 60 AS INT64) SECOND)

Every param the rule declares is used, and every one it uses is declared.
OBSERVABILITY_THRESHOLDS can set another number for any of them, and another
severity (observability.thresholds); a rule then runs with those, its
effective params, and each signal it starts records them in its evidence, as
`thresholds`.

A rule may also have a `trend`, which the signal's page charts (it never
changes what the rule finds, so it needs no new version):

    trend:
      label: Slowest warm answer, ms   # what the value is
      threshold: 5000                  # where the rule says breach: a number, or a param's name
      query: |                         # one row per subject and bucket
        SELECT ... AS subject, bucket, ... AS value

It reads facts, params and placeholders as the query does, over the window
the page shows.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from importlib import resources

from observability import facts
from observability.config import Dataset

SEVERITIES = ("critical", "warning", "info")
KEYS = {"id", "version", "severity", "title", "summary", "about", "restore", "lookback_minutes", "query"}
# What a rule's subjects are, by how they are written:
ABOUT = {
    "sender": "PROJECT/SENDER, and maybe more after it",
    "service": "a service of the SLA block",
    "site": "a target of the uptime probe",
    "incident": "a service, or PROJECT/SENDER when its evidence's kind is heartbeat",
    "repository": "OWNER/NAME, and maybe more after it",
    "need": "OWNER/NAME/UNIT/NEED",
    "doc": "OWNER/NAME/PATH",
    "fleet": "a fleet run, or the state repository whose runs they are",
    "node": "TAG/NODE, and maybe more after it",
    "watching": "a part of the watching itself: ingest, a probe, a rule",
}
# The rule that is evaluated after all others, on how they went.
LAST = "rule_failing"
# What a subject is when it names no service, so the rule's file does.
NAMELESS = ("fleet", "watching")
OPTIONAL = {"trend", "params", "service"}
TREND_KEYS = {"label", "threshold", "query"}
FACT = re.compile(r"\{\{fact:([a-z_]+)\}\}")
PARAM = re.compile(r"\{\{param:([a-z_]+)\}\}")
TITLED = re.compile(r"\{([a-z_]+)\}")
PARAM_NAME = re.compile(r"[a-z_]+")
# Anything in double braces: each must be a fact, a param or a known placeholder.
BRACED = re.compile(r"\{\{(.*?)\}\}")
KNOWN = {"now", "projects", "always_senders", "expected_senders", "project_windows", "listed_senders",
         "failing_rules"}


@dataclass(frozen=True)
class Trend:
    label: str
    threshold: float | str  # a number, or the name of one of the rule's params
    query: str


@dataclass(frozen=True)
class Rule:
    id: str
    version: str
    severity: str
    title: str
    summary: str
    lookback_minutes: int
    query: str
    about: str
    restore: str
    trend: Trend | None = None
    service: str = ""  # whose work it is about, when no subject says (NAMELESS)
    # Its params, by name: the file's defaults, or the effective ones once
    # OBSERVABILITY_THRESHOLDS is applied (observability.thresholds).
    params: dict[str, float] = field(default_factory=dict)

    def sql(self, datasets: list[Dataset], always: list[tuple[str, str]], now: datetime,
            expected: list[tuple[str, str, str, float]] | None = None,
            windows: list[tuple[str, float]] | None = None,
            listed: list[tuple[str, str, str]] | None = None,
            failing: list[tuple[str, str, str]] | None = None) -> str:
        """The query for these datasets and senders, at `now`, with the rule's params:
        `expected` each sender with its tier and silence, `windows` each project's,
        `listed` every sender the configuration names, with its kind, `failing` each rule
        that failed, since when and why."""
        return render(self.query, self.lookback_minutes, datasets, always, now, self.params, expected, windows,
                      listed, failing)

    def trend_sql(self, datasets: list[Dataset], minutes: int, now: datetime) -> str:
        """The trend's query, over `minutes` up to `now`, with the rule's params."""
        assert self.trend is not None
        return render(self.trend.query, minutes, datasets, [], now, self.params)

    def said(self, subject: str, evidence: dict) -> str:
        """Its title for one signal. What an older signal's evidence lacks stands as its subject."""
        known = {"subject": subject, **within(self.about, subject), **evidence}
        return TITLED.sub(lambda m: str(known.get(m.group(1), subject)), self.title)

    @property
    def threshold(self) -> float:
        """Where its trend says breach, with the rule's params."""
        assert self.trend is not None
        found = self.trend.threshold
        return float(self.params[found] if isinstance(found, str) else found)


# What a subject of these holds besides whose it is: a node and what on it, and a repository's doc.
WITHIN = {"node": re.compile(r"[^/]*/(?P<node>[^/:]*)[/:]?(?P<name>.*)", re.S),
          "doc": re.compile(r"[^/]*/[^/]*/(?P<doc>.*)", re.S)}


def within(about: str, subject: str) -> dict[str, str]:
    found = WITHIN[about].fullmatch(subject) if about in WITHIN else None
    return found.groupdict() if found else {}


def number(value: float) -> str:
    """A param's number as SQL reads it."""
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def render(query: str, lookback_minutes: int, datasets: list[Dataset], always: list[tuple[str, str]],
           now: datetime, params: dict[str, float] | None = None,
           expected: list[tuple[str, str, str, float]] | None = None,
           windows: list[tuple[str, float]] | None = None,
           listed: list[tuple[str, str, str]] | None = None,
           failing: list[tuple[str, str, str]] | None = None) -> str:
    """A query over the facts, its placeholders filled in: the rules', and any other
    reader's, such as the trends page. `params` are the effective params its
    `{{param:<name>}}` read."""
    known = facts.load()
    since = now - timedelta(minutes=lookback_minutes)
    given = params or {}
    text = PARAM.sub(lambda m: number(given[m.group(1)]), query)
    text = FACT.sub(lambda m: f"(\n{known[m.group(1)].union(datasets, since)}\n)", text)
    projects = [(d.project,) for d in datasets]
    senders = [(p, s, t, number(m)) for p, s, t, m in expected or []]
    project_windows = [(p, number(m)) for p, m in windows or []]
    return (text.replace("{{now}}", facts.timestamp(now))
            .replace("{{projects}}", table(("project",), projects))
            .replace("{{always_senders}}", table(("project", "sender_prefix"), always))
            .replace("{{expected_senders}}", table(("project", "sender_prefix", "tier", "silent_minutes"), senders))
            .replace("{{project_windows}}", table(("project", "silent_minutes"), project_windows))
            .replace("{{listed_senders}}", table(("project", "sender_prefix", "kind"), listed or []))
            # Last, so nothing in an error's own words is taken for a placeholder.
            .replace("{{failing_rules}}", table(("rule", "since", "why"), failing or [])))


def literal(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def table(columns: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    """A table of strings, as a subquery; with no rows, one that is empty."""
    if not rows:
        nulls = ", ".join(f"CAST(NULL AS STRING) AS {c}" for c in columns)
        return f"(SELECT {nulls} FROM UNNEST([1]) WHERE FALSE)"
    selects = [", ".join(f"{literal(v)} AS {c}" for v, c in zip(row, columns)) for row in rows]
    return "(" + " UNION ALL ".join(f"SELECT {s}" for s in selects) + ")"


def parse(name: str, data: object) -> Rule:
    """A rule from its file's YAML, each field checked."""
    if not isinstance(data, dict):
        raise ValueError(f"{name}.yaml: a rule is a mapping")
    missing, unknown = sorted(KEYS - set(data)), sorted(set(data) - KEYS - OPTIONAL)
    if missing or unknown:
        what = "; ".join(filter(None, [missing and f"no {', '.join(missing)}",
                                       unknown and f"no setting {', '.join(unknown)}"]))
        raise ValueError(f"{name}.yaml: {what}")
    if data["id"] != name:
        raise ValueError(f"{name}.yaml: its id is {data['id']}")
    if data["severity"] not in SEVERITIES:
        raise ValueError(f"{name}.yaml: severity is {', '.join(SEVERITIES)}, not {data['severity']}")
    if data["about"] not in ABOUT:
        raise ValueError(f"{name}.yaml: about is {', '.join(ABOUT)}, not {data['about']}")
    service = data.get("service", "")
    if (data["about"] in NAMELESS) != bool(service) or not isinstance(service, str):
        raise ValueError(f"{name}.yaml: a rule about {' or '.join(NAMELESS)}, and no other, names its service")
    if not isinstance(data["restore"], str) or not data["restore"].strip():
        raise ValueError(f"{name}.yaml: restore says in words what brings its subject back")
    if not isinstance(data["lookback_minutes"], int) or data["lookback_minutes"] < 2:
        raise ValueError(f"{name}.yaml: lookback_minutes is a whole number of minutes, at least 2")
    declared = params(name, data.get("params"))
    title = str(data["title"])
    if unknown := sorted(c for c in TITLED.findall(title) if not re.search(rf"\b{c}\b", str(data["query"]))):
        raise ValueError(f"{name}.yaml: its title names {', '.join(unknown)}, which its query doesn't give")
    query = checked(name, str(data["query"]), declared)
    found = trend(name, data.get("trend"), declared)
    used = set(PARAM.findall(query))
    if found is not None:
        used |= set(PARAM.findall(found.query)) | ({found.threshold} if isinstance(found.threshold, str) else set())
    unused = sorted(set(declared) - used)
    if unused:
        raise ValueError(f"{name}.yaml: no query uses the param {', '.join(unused)}")
    return Rule(id=name, version=str(data["version"]), severity=data["severity"], title=title, summary=str(data["summary"]),
                lookback_minutes=data["lookback_minutes"], query=query, about=data["about"],
                restore=data["restore"].strip(), trend=found, service=service, params=declared)


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_threshold(value: object) -> bool:
    """A param's number: finite and above 0, so no nan, inf, 0 or less."""
    return is_number(value) and math.isfinite(value) and value > 0


def params(name: str, data: object) -> dict[str, float]:
    """A rule's params, each a name and a finite number above 0."""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{name}.yaml: params maps each name to a number")
    for key, value in data.items():
        if not isinstance(key, str) or not PARAM_NAME.fullmatch(key):
            raise ValueError(f"{name}.yaml: a param's name is lowercase letters and underscores, not {key}")
        if not is_threshold(value):
            raise ValueError(f"{name}.yaml: the param {key} is a finite number above 0, not {value}")
    return dict(data)


def checked(name: str, query: str, declared: dict[str, float]) -> str:
    """`query`, once every fact, param and placeholder in it is known."""
    for inside in BRACED.findall(query):
        kind, _, what = inside.partition(":")
        if kind == "fact" and FACT.fullmatch(f"{{{{{inside}}}}}"):
            if what not in facts.load():
                raise ValueError(f"{name}.yaml: there is no fact {what}")
        elif kind == "param" and PARAM.fullmatch(f"{{{{{inside}}}}}"):
            if what not in declared:
                raise ValueError(f"{name}.yaml: {{{{param:{what}}}}} is not among its params")
        elif inside not in KNOWN:
            raise ValueError(f"{name}.yaml: there is no {{{{{inside}}}}}")
    return query


def trend(name: str, data: object, declared: dict[str, float]) -> Trend | None:
    if data is None:
        return None
    if not isinstance(data, dict) or set(data) != TREND_KEYS:
        raise ValueError(f"{name}.yaml: a trend has {', '.join(sorted(TREND_KEYS))}, and nothing else")
    threshold = data["threshold"]
    if isinstance(threshold, str):
        if threshold not in declared:
            raise ValueError(f"{name}.yaml: a trend's threshold {threshold} is not among its params")
    elif not is_number(threshold):
        raise ValueError(f"{name}.yaml: a trend's threshold is a number, or one of its params")
    return Trend(label=str(data["label"]), threshold=threshold if isinstance(threshold, str) else float(threshold),
                 query=checked(name, str(data["query"]), declared))


def load() -> dict[str, Rule]:
    """Every rule in this package, by id."""
    import yaml  # noqa: PLC0415 - only the rules need it

    files = sorted(f for f in resources.files(__name__).iterdir() if f.name.endswith(".yaml"))
    return {rule.id: rule for rule in (parse(f.name.removesuffix(".yaml"), yaml.safe_load(f.read_text()))
                                       for f in files)}
