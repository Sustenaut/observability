# observability

Trends across Sustenaut's services, behind the team sign-in.

Each service logs its calls to outside services (see
[integrations](https://github.com/Sustenaut/integrations)). Observability reads
those logs, turns them into signals with versioned rules, and shows the trends.
It gathers and reports; it never acts on what it finds. Acting on a signal is
another service's job.

This repository is code only. Which services and datasets it reads is
configuration, given where it runs, so nothing here names them.

## Facts

A fact is what the call log says, before any rule judges it: one versioned
BigQuery query under `src/observability/facts/`, whose header names it and
gives its version. The version goes up whenever a change could change a row,
and every row carries `fact` and `fact_version`, so each signal can be traced
to the query it came from.

| Fact | Reads | One row per |
|---|---|---|
| `sender_windows` | `status` | kind, sender prefix and two-minute bucket |
| `sender_instances` | `status` | instance (pod or Cloud Run revision) that reported, with its sender and deployment |
| `call_rollups` | `calls` | scope, app, plugin, operation and two-minute bucket |
| `need_states` | `convergence.need_states` | deploy service need and walk |
| `fleet_runs` | `convergence.fleet_runs` | convergence engine's look at a fleet run, or change of a start's state |
| `pubrules_checks` | `platform.pubrules_checks` | repository, check and night |
| `doc_link_checks` | `platform.doc_link_checks` | repository, doc, checker and night |
| `uptime_probes` | `observability.uptime_probes` | target and run of the uptime probe |
| `incidents` | `observability.incidents_view` | notification Cloud Monitoring sent of an SLA incident, opened or closed (shared-infra's `sla-monitoring.tf`), with its policy's labels: service, sender, tier, kind |

- **`sender_windows`** names a sender by its prefix, the pod or Cloud Run
  revision name without its generated suffix, since that suffix changes with
  each pod and revision. Rows of one bucket are merged: counts summed, the
  quickest and slowest answers kept, the median a count-weighted mean of the
  rows' medians (`page_ms_median_approximate` when more than one row
  answered), the largest buffer and any cold start. Ingest rows keep their own
  fields: what waits, what was rejected and loaded, the day's load jobs,
  whether storage answered, and the problems. A bucket with no row is a
  sender's silence; the fact records only what was reported.
- **`sender_instances`** keeps what `sender_windows` merges away: each instance by
  its own name, with its sender (the prefix, as above), its first and last report,
  how many, and the integrations versions it ran. Its `generation` is the deployment
  the name says it belongs to: a Deployment pod's ReplicaSet (`app-7d9f8c6b5d` of
  `app-7d9f8c6b5d-x2k4p`, which its replicas share), a Cloud Run revision, a
  StatefulSet (`worker` of `worker-0` and `worker-1`), or else the name itself. The
  call log records no namespace, so two Deployments of one name in two namespaces
  are two generations only while their pod templates differ, as they did for
  release-controlplane's two owners.
- **`call_rollups`** counts each app's calls, its errors by outcome
  (`refused`, `unavailable`) and retries, with the median and slowest latency.
  Its `scope` is `plugin` for calls to outside services and `request_total`
  for the `service-total` and `client-total` operations, which time a whole
  request: a rule about plugins reads only `scope = 'plugin'`.
- **`need_states`** is what the convergence engine found of each deploy
  service's needs in each walk, from the one table `convergence.need_states`
  (the integrations ingest pod loads it from storage's `need-states` buffer),
  not a project's call log: a fact whose `reads` is `dataset.table` reads that
  table once, whatever the call log datasets.
- **`fleet_runs`** is what the convergence engine said of the fleet-wide runs a state
  repository's `fleet-runs.json` asks it to start (the nightly, security, ...), from the one
  table `convergence.fleet_runs` (loaded from storage's `fleet-runs` buffer): a `look` per
  run every 30 minutes, announcing its next time (`slot`) and the commit it read, and a
  `start` each time a start's state changes, its newest fact its state. The table's `by`
  column (a person's email on a Run now) is not read, so no signal or post can carry it.
- **`pubrules_checks`** is how each repository on the release board stood against
  pubrules, night by night: release-controlplane's nightly records its `pin` (the pubrules
  it pins against the latest release) and `sync` (main's `pubrules sync --check`), passes
  as well as failures, with the versions, main's commit and run, and the fix, in the
  one append-only table `platform.pubrules_checks` (loaded from storage's
  `pubrules-checks` buffer).
- **`doc_link_checks`** is how each doc's links answered, night by night: a content
  repository's nightly link check (pubrules' `job-doc-links`, `pubdoc review --only links
  --json`, through the home node the repository attached) records each doc's checker
  result, passes as well as failures, and `unchecked` when it could not try them, in the
  one append-only table `platform.doc_link_checks` (loaded from storage's
  `doc-link-checks` buffer). `advisory` says the run blocked nothing; the status is the
  checker's own verdict.

Which datasets are read is configuration: `OBSERVABILITY_DATASETS` lists them,
comma-separated, and a dataset `calls_<project>` is that project's.

```sh
bin/observability facts                                 # each fact and its version
bin/observability facts sender_windows --dataset calls_example
```

prints the query, for every dataset given, as one `UNION ALL`. The suite runs
each fact on fixture rows in DuckDB, its SQL put in DuckDB's dialect by
sqlglot, so CI needs no BigQuery; `tests/schemas/` holds the call log's
columns.
## Uptime

The uptime probe (`observability.uptime`) requests each site's health URL from
outside the server it watches, so it still reports when that server is down. Every
other part of observability reads what services report; this is the one check that
doesn't depend on them.

- **Targets** are the repository variable `UPTIME_TARGETS`, a JSON list of
  `{"name", "url", "expect_status", "channel"}`. `expect_status` defaults to 200. A
  redirect is compared, not followed, so a site behind sign-in can be probed by the
  redirect it answers with. No target is named here. Each run tries every target at
  once, and a failing one a second time after 5 s, each try waiting 10 s at most.
- **Where it runs:** the Cloud Run job `observability-uptime`, which Cloud Scheduler
  starts every five minutes (Sustenaut/shared-infra's `infra/uptime.tf`), off the k3s
  server. It replaces `.github/workflows/uptime.yml`, whose five-minute cron GitHub
  ran 51 times in 13 days; that workflow stays, posting as below, until the job has
  proven itself, and then goes.

### Recording, on Cloud Run

With `UPTIME_TABLE` set (`project.dataset.table`), each run appends one row per
target to that BigQuery table, `observability.uptime_probes`, up or not: when, the
run (`execution`, Cloud Run's `CLOUD_RUN_EXECUTION`), the target and its URL, whether
it was up, the status it answered and the one expected, what the last try found, how
many tries and how long the last took. It keeps no state and posts nothing. The rows
are the fact `uptime_probes`, and the rules decide:

- `uptime_down` (critical): a target whose newest `failed_runs` probes (2) all failed;
  the next run it answers ends it.
- `uptime_silent` (critical): no row for more than `silent_minutes` (15), three runs
  missed.

The notifier posts them, routed by `NOTIFIER_ROUTES` (a target's subject is its name),
as every other signal: a target's `channel` is the old path's alone.

The job reaches BigQuery as `observability-uptime`, the account attached to it: the
metadata server gives its token, so there is no key. That account may only stream rows
into that one table (a custom role with `bigquery.tables.updateData` and no BigQuery
jobs), so it can't load, change or delete a row: the table is the record of every
site's answers. A run in which any target failed exits 1. Since the evaluator and
the notifier run on the server the probe watches, Google's own alert is the backup
while it is down: two failed runs in ten minutes, or none for half an hour, emails the
team (shared-infra's `infra/uptime.tf`).

`deploy.yml`'s `uptime` job sets the job's image (the version the service's newest deployment
names, so it goes back with the service, through shared-infra's `ghcr` remote repository, as Cloud Run pulls only from Artifact Registry),
its command and its settings, `UPTIME_TARGETS` and `UPTIME_TABLE`, as
`observability-uptime-deploy` through the GitHub Workload Identity pool, which only main
may ask. It needs the repository variable `UPTIME_CLOUD_RUN`, the JSON
`terraform -chdir=infra output -raw uptime_cloud_run` prints in shared-infra: the
project, region, job, image, table, pool provider and account. Like the targets, it
is kept in the owner's state repository (`pubfleet variables --apply` sets it and
runs the deploy). Until it is set, the job runs Google's sample job.

```sh
UPTIME_TABLE=example.observability.uptime_probes \
  UPTIME_TARGETS='[{"name": "example", "url": "https://example.test/healthz"}]' \
  PYTHONPATH=src python3 -m observability.uptime
```

### Posting, from GitHub Actions

Without `UPTIME_TABLE`, as `.github/workflows/uptime.yml` runs it:

- **Down** means two runs in a row failed. The state between runs, each target's
  failures in a row, is a small file, `uptime-state.json` in the working directory,
  kept in the Actions cache. If the cache is lost, the next run starts afresh.
- **Alerts:** going down and recovering are posted by the Sustenaut Slack bot
  (`SUSTENAUT_SLACK_BOT_TOKEN`, `chat.postMessage`), one post per channel: each
  target's `channel` (a channel's or a person's id), or the default
  `UPTIME_SLACK_CHANNEL`. Slack answers 200 even to a post it refuses, so the probe
  reads its `ok` and fails the run with Slack's reason. Without the token nothing is
  posted, and without the default nothing is posted for the targets that have no
  channel of their own. A run fails while any target is down, so GitHub's failed-run
  email is the backup.

```sh
UPTIME_TARGETS='[{"name": "example", "url": "https://example.test/healthz"}]' \
  PYTHONPATH=src python3 -m observability.uptime
```

**Setting it up.** The bot's token is a secret: Bitwarden's Sustenaut project keeps
it as `slack-bot-token`, and `pubrules.json`'s `secrets` list sends it here as
`SUSTENAUT_SLACK_BOT_TOKEN`:

```sh
./with-secrets ./pubsec app-secrets --check   # names and lengths only; sends nothing
./with-secrets ./pubsec app-secrets
```

The channel and the targets aren't secrets: they are the repository variables
`UPTIME_SLACK_CHANNEL` and `UPTIME_TARGETS`, which `pubrules.json`'s `variables` block
declares and the owner's state repository keeps (`pubfleet variables --apply` sets
them). To change the targets, change them there. The bot must be in each channel it
posts to; a direct message needs nothing more.

GitHub turns off a public repository's scheduled workflows after 60 days
without activity in it. If it does, re-enable the workflow from the
Actions tab.

## Signals

A signal is one rule's finding about one subject over a span of time:

| Field | Meaning |
|---|---|
| `rule_id`, `rule_version` | The rule that found it, and which version of it |
| `subject` | What it is about |
| `severity` | How much it matters |
| `started_at`, `ended_at` | When it began, and ended (empty while it lasts) |
| `evidence` | The facts the rule found it from |
| `emitted_at` | When it was written |

A rule's version changes whenever what it finds could change, so every
signal can be traced to the exact rule that produced it.

A signal is written twice: when it starts, with `ended_at` empty, and when
it ends, with the same `started_at`. A breach that lasts is written once,
not on every run.

## Rules

A rule is one YAML file under `src/observability/rules/`: its `id`,
`version`, `severity` (`critical`, `warning` or `info`), a one-line
`title` (what is wrong in a few words, naming `{subject}` or a column of its query), `summary`,
`about` (what its subjects are: a `sender`, a `site`, a `node`; the loader lists
them), `restore` (in words, what brings its subject back), `lookback_minutes`, and a BigQuery
`query` over the facts. One about a `fleet` run or the `watching` also names the `service` whose
work it is. `title`, `about` and `restore` are for whoever reads a signal, and changing
one is no new version. The query returns one row per subject in breach now; `subject` names it, and
every other column is the signal's evidence. It reads `{{fact:<id>}}` (every
dataset's rows, from its lookback on), and may use `{{now}}`,
`{{projects}}`, `{{always_senders}}`, `{{expected_senders}}` (each expected sender with
its `tier` and `silent_minutes`), `{{project_windows}}` (each project's
`silent_minutes` for the ingest pod's reports: its quickest expected sender's, or the
longest tier's for a project with none) and `{{listed_senders}}` (every sender
`OBSERVABILITY_SENDERS` names, with its kind, on-demand ones too). `rule_failing` alone reads
`{{failing_rules}}`, the rules that failed in this run: it is evaluated after the others.

A rule may have `params`: its thresholds, each a name (lowercase letters and
underscores) and a number, its default. The query reads one as
`{{param:<name>}}`, which becomes the number, and a `trend`'s `threshold` may be a
number or a param's name. The loader refuses a `{{param:<name>}}` the rule doesn't
declare, a param it declares and never uses, and any other `{{...}}` it doesn't know.

```yaml
params:
  silent_minutes: 10
query: |
  ... WHERE seen.last_seen < TIMESTAMP_SUB({{now}},
                INTERVAL CAST({{param:silent_minutes}} * 60 AS INT64) SECOND)
```

| Rule | Severity | Params (defaults) | Finds |
|---|---|---|---|
| `sender_silent` | critical | | an expected sender with no report for longer than its tier's `silent_minutes` (below), or never seen; one signal a sender, whose evidence has its `tier` and `silent_minutes` |
| `ingest_silent` | critical | `margin_minutes: 5` | the ingest pod having reported nothing for one or more projects for longer than the project's window and `margin_minutes`: one signal, subject `ingest`, whose evidence lists the silent `projects` (comma-separated) and the `oldest_last_seen` |
| `storage_unreachable` | critical | `failed_cycles: 3`, `window_cycles: 5` | storage failing the ingest pod in `failed_cycles` or more of its newest `window_cycles` cycles (two-minute buckets, across every project: a cycle failed when any project's did): one signal, subject `storage`, whose evidence has the `failed` count, the `cycles` judged, the failing `projects`, the `latest_failure` and its `problems` |
| `storage_errors` | warning | | storage not answering the ingest pod for a project in its latest cycle, one signal a project |
| `storage_failures` | warning | | a sender failing to write to storage in the last 6 minutes |
| `drops` | warning | | a sender dropping call records in the last 6 minutes |
| `inbox_stale` | warning | | a file waiting more than 10 minutes in a project's inbox, by the newest sweep (a pass on the files storage told of lists nothing) |
| `rejected_files` | warning | | files in a project's buffer that couldn't load, by the newest listing of it, up to ten hours back |
| `load_jobs_near_limit` | warning | | more than 1,200 of the 1,400 load jobs a table used today |
| `plugin_errors` | warning | | more than 5% of an app's calls to a plugin failing over 30 minutes, out of at least 20 |
| `slow_pages` | warning | | a warm sender answering slower than 5 seconds in the last 6 minutes |
| `cold_start_share` | info | | the share of a sender's answering windows in the last day that began cold |
| `need_drift` | warning | | a deploy service's need the latest walk found drifted, or missing or blocked after a ready walk in the last 30 days; it ends when a walk finds it ready (an `unknown` need, one the walk couldn't check, is not drift) |
| `drill_due` | warning | | a service's backup whose last drill failed with none passed since, or that none has passed for longer than its declaration in `drills.json` allows and 10 days more; the convergence engine says so on every walk, and a drill that passes ends it. It looks back a day, so a declaration taken out ends it too. `need_drift` leaves these out |
| `deploy_held` | warning | `held_minutes: 1440` | a service that went back to an earlier version and has been held there for longer than `held_minutes`, so what was merged since isn't deployed; the convergence engine says on every walk whether a unit is held, and "Deploy main again" ends it. One signal a unit, whose evidence has the `version` and `held_since`. It looks back a week, so from a hold's eighth day `held_since` is a week ago. `need_drift` leaves these out |
| `fleet_run_silent` | critical | `silent_minutes: 120` | a state repository whose fleet runs the convergence engine has not looked at for more than `silent_minutes` (it looks every 30): its loop, its file or storage stopped, and its times may pass unstarted. One signal per state repository, not per run, so taking a run out of the file is no silence; evidence has the `last_look` and the `runs`. It looks back a week |
| `fleet_run_unstarted` | critical | | a fleet run's time gone by unstarted, subject `run@time`: its newest start fact `skipped` or `lost`, or `not-started` or `cancelled` past the time and its `late_after_minutes`; or a time the engine's newest look before it announced, past its lateness, with no start of kind `time` for it (a start by a file change or a person doesn't count) while later looks show the run still declared. Evidence has the `state` and `why` (such as `HTTP 422`), never who pressed Run now. It looks back two days |
| `pubrules_drift` | warning | | a repository on the release board whose latest nightly check (`platform.pubrules_checks`) failed: it pins an older pubrules than the latest release, or main fails `pubrules sync --check`; the post gives the fix, and the next night's pass ends it. The nightly records passes too, so the table is the night-by-night record for audits |
| `link_dead` | warning | | a doc whose links the nightly link check (`doc_link_checks`, a content repository's `job-doc-links` through its attached home node) found failing on its three newest nights; the post gives the failing links and the run, and the next night that passes ends it |
| `links_unchecked` | warning | | a doc whose links the nightly link check could not try on its three newest nights (`unchecked`: no home node attached, or the node offline or not the exit in use; the notes say which); the next night that checks ends it |
| `uptime_down` | critical | `failed_runs: 2` | a target whose newest `failed_runs` uptime probes all failed (`uptime_probes`); one signal a target, ended by the next run it answers |
| `sla_incident` | critical | | a critical SLA incident Cloud Monitoring has open (shared-infra's `sla-monitoring.tf`: a site down from 2 regions twice, or a sender's heartbeat missing), from the `incidents` fact over `observability.incidents_view`: a signal opens with the incident's newest notification saying open and ends with the one saying closed. A sender's subject is `project/sender`, as `sender_silent`'s, and a site's its service, so `NOTIFIER_ROUTES`' subjects route both; evidence has the incident's id, policy, summary, link, kind, tier, severity and start. It looks back a week |
| `sla_incident_warning` | warning | | the same for an SLA incident Cloud Monitoring calls less than critical |
| `sender_unlisted` | warning | `min_reports: 1` | signal integrity: a sender writing the call log in the last ten hours (an idle sender's heartbeat is eight) that `OBSERVABILITY_SENDERS` doesn't name, under any kind, with at least `min_reports` reports; one signal a sender, subject `project/sender`, whose evidence has its `instances`, `reports`, `first_seen` and `last_seen`. Listing it, or its going quiet for ten hours, ends it |
| `sender_shared` | warning | `overlap_minutes: 20` | signal integrity: one sender name reporting from two deployments at once, in the last hour: two `generations` of `sender_instances` whose reports overlap for more than `overlap_minutes` (a rollout's old and new ReplicaSets overlap for a few); evidence has the `deployments`, their `generations`, the integrations `versions` and the `longest_overlap_minutes` |
| `uptime_silent` | critical | `silent_minutes: 15` | the uptime probe having recorded nothing for more than `silent_minutes`, or never: one signal, subject `uptime` |
| `node_silent` | critical | `offline_runs: 2` | node health: a watched tailnet node the control plane had offline in the node probe's latest `offline_runs` passes; subject `tag/node`, evidence its `project`, `last_seen` and `offline_since` |
| `node_unreadable` | warning | `failed_runs: 2` | node health: a node online whose Netdata the probe couldn't read in its latest `failed_runs` passes; evidence the `netdata_error` |
| `node_probe_silent` | critical | `silent_minutes: 15` | node health: the node probe having recorded nothing for more than `silent_minutes`, or never: one signal, subject `node-probe` |
| `node_alert` | critical | | node health: a Netdata alarm raised CRITICAL in the probe's latest pass, one signal per alarm, subject `tag/node/alarm` |
| `node_alert_warning` | warning | | the same for an alarm raised WARNING |
| `node_disk_high` | warning | `used_percent: 85` | node health: a mount at or above `used_percent` full in the latest pass, subject `tag/node:mount` |
| `node_stamp_stale` | critical | | node health: a stamp file (a backup's, a prune's, the link healer's) older than its own `max_age_minutes` from `NODE_PROBE`, subject `tag/node:stamp` |
| `node_service_down` | critical | `failed_runs: 2` | node health: a local HTTP check (such as Immich's ping) failing in the latest `failed_runs` passes, subject `tag/node:check` |
| `rule_failing` | warning | `failing_minutes: 10` | a rule whose query has failed for `failing_minutes` without a run in between that worked, so what it watches is not watched: one signal a rule, evidence `failing_since` and `why`, ended by the first run in which it works |

### Node health

Tailscale says whether a node is up, Netdata says whether it is healthy, and these
rules judge both. The node probe (`observability.nodes`, the Deployment `node-probe`)
runs in the cluster beside a tailscale sidecar in userspace mode, which joins the
tailnet as `tag:node-health`. The tailnet policy (Sustenaut/shared-infra's
`infra/tailnet-policy.hujson`) lets it reach the watched nodes' Netdata on tcp:19999,
and nothing reaches it. Nothing is installed on a node beyond Netdata, and no node holds
a credential. Every five minutes the probe:

- reads the sidecar's tailnet status: every peer carrying a watched tag, whether the
  control plane has it online, and when it was last seen;
- reads each online node's Netdata through the sidecar's outbound proxy: its raised
  alarms (`/api/v1/alarms`) and the charts `NODE_PROBE` allows
  (`/api/v1/allmetrics?format=json&filter=...`), giving each mount's disk use, the
  stamp files' ages (Netdata's `filecheck`) and the local HTTP checks (`httpcheck`);
- appends a row per node to `observability.node_probes` and a row per check to
  `observability.node_checks`, streamed in as `observability-node-probe`, which may only
  append;
- writes the heartbeat metric, as sustenaut-heartbeat like every sender, for itself (`observability/node-probe`) and, as each node
  (`<project>/<node>`), for every node that passed its paging checks: online, Netdata
  read, and every HTTP check answering. **A node's beat means "nothing here needs a
  page", not only "it is up"**, so the SLA block's absence alert pages through iLert
  when a node goes down, its Netdata stops answering, or a local service fails. The
  signals above carry the detail to Slack. When the probe itself stops, its own beat
  pages first, and every node's stops with it. When only the recording fails (a
  BigQuery outage), the nodes that passed still beat and only the probe's own beat is
  held back, so the outage pages once.

`NODE_PROBE` is a repository variable, JSON: `tags` maps each watched tag (without
`tag:`) to its project; `filter` is Netdata's chart pattern; `stamps` lists each stamp's
`name`, `chart`, `dimension` and `max_age_minutes`; `http` lists each check's `name`,
`chart` and `dimension`. A check a node's Netdata doesn't chart is not that node's.
A tag mapped to `null` is watched and recorded but never beats, so its nodes never page
(for a node that is only being tried out).

The sidecar keeps its tailnet state on the `node-probe-tailscale` volume and joins with
a one-time key. If that volume is lost, the key is already spent: rejoining needs a fresh
key (`terraform apply -replace=tailscale_tailnet_key.node_probe` in shared-infra, from CI)
moved into Bitwarden's `node-probe-tailnet-key` again.
Netdata's answers in the suite are hand-written from its API documentation, and are to
be replaced by recordings once the first node is on the tailnet: on the node, save
`curl -s 'http://127.0.0.1:19999/api/v1/allmetrics?format=json&filter=<NODE_PROBE filter>'`
(and `/api/v1/alarms`) over the fixture, and drop its `_hand_written` note.

### Signal integrity

`sender_unlisted` and `sender_shared` check the monitoring itself rather than the
services: whether what the call log says can be trusted to say which service is
silent. Both are warnings, posted to Slack by the notifier, never paged.

- **`sender_unlisted`**: `sender_silent` and Cloud Monitoring's heartbeat alert watch
  only the senders `OBSERVABILITY_SENDERS` names (release-state's SLA block, which
  `pubfleet variables` sets here), so a sender left out could go silent unseen. Its
  fix is the sender's tier in release-state's SLA block, `on-demand` for one whose
  silence is no fault.
- **`sender_shared`**: two deployments writing one project's call log as one sender
  look like one: the heartbeat alert and `sender_silent` see the sender alive while
  either reports, so the other's silence goes unseen, and its counters and page times
  are two services' mixed. Until 2026-12-08 release-controlplane's Deployments in the
  namespaces `release` and `release-schryer` were both `app`; its fix was
  `CALL_LOG_SENDER`, which gives each deployment's pods a sender of its own. The rule
  tells deployments apart by their ReplicaSets, as the call log records no namespace:
  two identical pod templates in two namespaces have one ReplicaSet hash and look like
  replicas. A report's namespace (integrations' `StorageSink` writing the pod's
  `POD_NAMESPACE`, from the downward API, into a new `status` column) would make it
  exact.

Listed but silent is not theirs: `sender_silent` and the heartbeat alert say that.

**Thresholds** are configuration too: `OBSERVABILITY_THRESHOLDS`, YAML or JSON, a
versioned block that gives a rule's params other numbers and may give it another
severity. A rule or param it leaves out keeps the rule file's default, and empty or
unset every rule runs as its file says. It names only rules there are and params they
have, each value a finite number above 0 and a severity `critical`, `warning` or `info`; anything else,
or a version other than 1 or 2, is refused, and the evaluator (and the page) won't start.

Version 2 also has `tiers`, how each kind of sender reports: a tier's
`deadline_seconds` (how long a call waits before its file goes), `heartbeat_seconds`
(how often a sender with no calls still reports) and `silent_minutes` (how long it may
go unseen before `sender_silent` says so). The senders read the first two as
`CALL_LOG_DEADLINE_SECONDS` and `CALL_LOG_HEARTBEAT_SECONDS` (integrations'
`StorageSink`); here they are checked, and release-state holds each repository's to its
tier. A tier's `silent_minutes` is at least its heartbeat and seven minutes (the ingest
pod's wait and 120 s batch gap, the load, and the evaluator's two-minute cycle), or the
block is refused, as a sender reporting on time would otherwise be called silent. Left out, they are:

| Tier | `deadline_seconds` | `heartbeat_seconds` | `silent_minutes` |
|---|---|---|---|
| `tight` | 30 | 300 | 15 |
| `idle` | 28800 | 28800 | 540 |
| `cycle` | 120 | 120 | 10 |

```yaml
version: 2
tiers:
  idle:
    silent_minutes: 600
rules:
  ingest_silent:
    margin_minutes: 10
  storage_unreachable:
    failed_cycles: 4
    window_cycles: 6
    severity: warning
```

`storage_unreachable`'s 20-minute lookback holds about 9 two-minute buckets, so a
`window_cycles` above about 9 also needs a longer `lookback_minutes` in its rule file.

`bin/observability thresholds --check` checks `OBSERVABILITY_THRESHOLDS` from the
environment as the evaluator would, and exits 2 with the reason it would refuse it.
Version 1 is read as version 2 through the chained transformers
(`thresholds.TRANSFORMS`, one a version): `sender_silent`'s `silent_minutes` becomes the
`cycle` tier's `silent_minutes` (every version 1 sender reported every two minutes), and
`ingest_silent`'s becomes its `margin_minutes` past it (at least 1). `bin/observability thresholds --upgrade` prints
the block at the latest version, as JSON, for the state repository to keep.
release-state's CI checks a file holding the block with
`OBSERVABILITY_THRESHOLDS="$(cat <file>)" observability thresholds --check`.

Each signal a rule with params starts records the ones it ran with in its evidence, as
`thresholds` (`{"silent_minutes": 10}`), so its history says which threshold applied
when they change. The signal's page charts the trend against the effective threshold
and lists the rule's thresholds as they are now, and the trends page calls a sender
silent after its tier's `silent_minutes`.

**Senders** are configuration: `OBSERVABILITY_SENDERS` maps each project to
its sender prefixes, each with how it reports: `tight` (a file once a call has waited
its tier's short deadline, and a report alone every five minutes), `idle` (the same,
hours apart), `cycle` (a file every two minutes, as every sender once did), `always`
(the old name for `cycle`, which still means it) or `on-demand` (it runs only when
asked, as a Cloud Run service scaled to zero does). Every kind but `on-demand` is
expected, and silent after its tier's `silent_minutes`.

```yaml
example:
  app: tight
  worker: idle
  plan: on-demand
```

A sender's counters (drops, storage failures, page times, cold starts) ride in its
next file, and its report's `at` is when that file went, so `storage_failures`,
`drops` and `slow_pages` see them in the minutes after it arrives, whatever its tier.
A tight or idle sender's page times cover the time since its last file rather than two
minutes, so `cold_start_share` counts its files, not two-minute windows.

## The evaluator

`observability evaluate` runs every rule against BigQuery and prints the
signals that start and end now, one JSON line each, in the shape of
`observability.signals`. It reads the signals still open from that table,
so an open signal isn't written again. A rule whose query fails ends none
of its signals, because not knowing isn't all clear, and the run then exits
1. Its settings:

| Variable | What |
|---|---|
| `OBSERVABILITY_DATASETS` | the call log datasets to read |
| `OBSERVABILITY_SENDERS` | the senders each project should have (above) |
| `OBSERVABILITY_THRESHOLDS` | other thresholds and severities for the rules (above; optional) |
| `OBSERVABILITY_GOOGLE_CREDENTIAL_FILE` | the Google credential's file: in the cluster, `k8s/google-credential.yaml`'s external_account credential, so the pod acts as `observability-reader` through Workload Identity with no key; a service account's key file works too |
| `OBSERVABILITY_STORAGE_URL` | storage's address, to write the signals there (optional) |

It needs the `evaluator` extra (`pip install '.[evaluator]'`): PyYAML, and
the integrations library, whose `Caller` makes each BigQuery and storage
call with its class's timeout and retries, and fastavro.

With `OBSERVABILITY_STORAGE_URL` set, each run also writes its signals as one
Avro file to storage's `signals` tenant, under `inbox/signals/<date>/`, with
the pod's projected token from `/var/run/secrets/storage.sustenaut.eu/token`.
The integrations ingest pod loads that inbox into `observability.signals` and
deletes what it loaded. Until a file is loaded, the evaluator reads it back:
the open signals are those in the table, with the starts and ends still in
the inbox laid over them. It reads the inbox before the table, so a file
loaded in between is seen twice, never missed. Without the variable it only
prints.

Once its signals are written, the run says so in storage's `observability` tenant, whose head
`evaluated` names a small file: `{"at": "…", "failed": {"RULE": {"since": "…", "why": "…"}}}`. It
is written when what failed changes, and otherwise every five minutes. So no signal open means
that nothing is wrong only while `at` is recent and `failed` is empty. A run that can't read the
last one's file evaluates every rule but `rule_failing`. When storage did not answer it says nothing
new; a file it could not make sense of it replaces.

## The trends page

`observability.sustenaut.eu/trends/integrations` shows the last day, behind the team
sign-in: plain HTML from the server, with no script, never cached. It shows:

- **Signals**: those open, critical first, with their evidence, and those that ended in
  the last day, from `observability.signals`. Each subject links to its signal's page.
- **Calls by plugin**: each app's calls, errors (refused or unavailable) and their share,
  the typical latency (the bucket medians, weighted by calls) and the slowest, from
  `call_rollups` (calls to outside services only, not request totals).
- **Senders**: every sender and ingest pod seen in the last day, and every one
  `OBSERVABILITY_SENDERS` expects, with its last report and its state: reporting, on
  demand, or silent (an expected sender quiet for longer than its tier's
  `silent_minutes`).
- **Page times**: the newest 30 two-minute windows of each sender that answered
  requests, with their quickest, median and slowest answers, and cold starts marked.

It runs as `observability.page.main:app` in its own pod (`k8s/page.yaml`), reading
BigQuery with the reader's key. `k8s/oauth2-proxy.yaml` signs people in with the team
realm at auth.sustenaut.eu and lets in only those with the role `observability`; who has
it is the team access page, auth.sustenaut.eu/realms/team/access. Only the proxy may
reach the page (`k8s/admin/network-policy.yaml`), and the ingress routes everything to
the proxy. The sign-in client is sustenaut.eu's, for its team sites: the deploy walk
(below) adds this site to it with Sustenaut/auth's `register-app.py`, approved by a DNS
record, and puts it in the Secret `observability-oidc`.

## A signal's page

Each signal has a page of its own, behind the same sign-in, gathering what lies behind
it. A notifier's message links here. The address never changes, whether the signal is
open or has ended:

```
https://observability.sustenaut.eu/signals/<rule_id>/<started>/<subject>
```

`started` is the signal's `started_at` in UTC as `YYYYMMDDTHHMMSSZ`, with `.ffffff`
before the `Z` when it has microseconds. `subject` comes last, percent-encoded except
for `/`, so `example/app` reads as it is. `observability.links` makes the address
(`signal_url(rule_id, subject, started_at)`) and reads it back. It needs nothing installed,
so another repository can depend on this package for it alone.

The page shows:

- **The signal**: its rule and the rule's version, severity, subject, when it started, and
  whether it is open or how long it lasted, with its evidence.
- **The trend**: the value the rule tests, against its threshold, from the hour before the
  signal began to half an hour after it ended (or now), as an inline SVG with the signal's
  span shaded. It comes from the rule's optional `trend`, which `drops`, `storage_failures`,
  `slow_pages` and `plugin_errors` have; the other rules don't have one yet.
- **The windows around it**: the facts the evidence names over the same span. A sender's
  windows (reports, calls, drops, failed writes and page times), the ingest pod's
  (waiting and rejected files) for a project, or an app's calls to a plugin.
- **The rule's other signals** for the same subject in the last 30 days, each linking to
  its own page.
- **The rule**: its lookback and its query.

An address that names no signal, a rule there isn't, or a malformed time is a 404. The
page reads the same tables as the trends page, with the same key: the reader already sees
`observability.signals` and the call log datasets.

The page is read-only. Later it is where rules are configured: an edit there will open a
pull request here, so rules and their routes stay versioned files.

## What the console asks

The console's Health pages (Sustenaut/console) are drawn from four paths, which only read:

| Path | What it answers |
|---|---|
| `GET /console/health` | what is wrong now: one entry in `services` for each service with a signal open, the worst first, `watching` for what is wrong with the watching itself, and `ended` for the last day |
| `GET /console/health/services/NAME` | one service: its signals `open`, and those `ended` in the last 30 days |
| `GET /console/health/slas` | every service of `OBSERVABILITY_SERVICES`: how soon its failure is noticed, by `uptime` and by each of its `senders`, and how soon it is expected back (`uptime`'s `recovery`, null until pubfleet says it); the uptime probe's last `answer`, null when it wasn't probed in the last 15 minutes, as a site that isn't in `UPTIME_TARGETS` never is; and its `outages` of the last 30 days, which are Cloud Monitoring's uptime incidents, those that overlap as one, or null when they aren't known. An outage that lasts has no `ended`; one whose end was never said has no `seconds` either. An outage's `back` holds it against `recovery`: it began up to the time to notice before its record does, so it is `met` when even with that it is within, `missed` when the record alone is past it, and `unknown` in between, while it lasts within it, or when its end was never said. `others` are the sites that are probed and in no SLA |
| `GET /console/health/chart?rule=&started=&subject=` | the rule's trend around one signal; `started` is the signal's `key` |

- **Whether it can be known.** `sure` is true only while the rules ran in the last ten minutes, every
  one worked, no signal about the watching itself is open, and BigQuery and storage both
  answered. Without it an empty list doesn't mean that nothing is wrong; `ran`, `failed` and
  `unanswered` say why.
- **Which service.** A rule's `about` says how its subjects are written, and
  `observability.services` finds the service among `OBSERVABILITY_SERVICES`, which pubfleet
  derives from release-state's SLA block: a site by its address, a sender by its project, a need
  by its repository. A rule about a fleet run or the watching names the service in its file. What
  can't be placed keeps its own name.
- **Who was told.** Each signal's `slack` says of its start, and of its end once it has one, whether
  Slack was told: `told` with `at`, `left_out` when no route of the notifier's posts it, `not_told`, or
  `unknown`. It comes from what the notifier keeps, which forgets a signal a week after its end; `told`
  is false when that can't be read. `phone` marks what Cloud Monitoring is set to page through iLert.
  Whether anyone was reached is not known here.
- **How fresh.** The signals waiting in storage's inbox count at once. One read serves everyone for
  a minute (ten seconds when a part didn't answer), so BigQuery is asked once a minute at most.
- **Who may ask.** The console's server sends the token of the person looking, traded for this
  service alone, and `integrations.team_realm` checks it: the issuer, audience and client in
  `k8s/page.yaml`, and the role `observability`. The proxy lets these paths through unsigned, and no
  `X-Forwarded-*` header is read on them.

## Deploying

The evaluator runs on the shared k3s server, in namespace `observability`, as the
CronJob in `k8s/evaluator.yaml`: every two minutes, one run at a time, each stopped
if it overruns. It is the service account `evaluator`, which is the principal storage's
`signals` tenant lets write (`k8s:observability/evaluator`), with a projected token
for storage and no Kubernetes API token.

To go back to a version that ran before, start `deploy.yml` by hand with `commit`, all 40
characters of it. Its image is kept, so nothing is built. The versions there are to go back
to are the [deployments](https://github.com/Sustenaut/observability/deployments/main) that succeeded. From
then on merges are not deployed, until someone starts `deploy.yml` with `end_hold`.

On each merge to main, `.github/workflows/image.yml` builds the image (`Dockerfile`, from the
hash-locked `evaluator-requirements.lock`) while CI runs, and then `deploy.yml` takes it and
applies `k8s/` with pubdeploy's `k8s-deploy.yml`, once `DEPLOY_OBSERVABILITY` is `on`. Its settings are the
repository variables `OBSERVABILITY_DATASETS` (the call log datasets, comma-separated),
`OBSERVABILITY_SENDERS` and `OBSERVABILITY_THRESHOLDS` (YAML or JSON, above) and
`OBSERVABILITY_SERVICES` (JSON, for the console's paths), which
become the ConfigMap `evaluator-settings`. They aren't secrets, so they aren't in Bitwarden: `pubrules.json`'s
`variables` block names them, and the owner's state repository keeps their values and
sets them (`pubfleet variables --apply`, which then runs the deploy). By hand:

```sh
gh variable set OBSERVABILITY_DATASETS -R Sustenaut/observability --body 'calls_example,calls_other'
gh variable set OBSERVABILITY_SENDERS -R Sustenaut/observability --body '{"example": {"app": "always"}}'
gh variable set OBSERVABILITY_THRESHOLDS -R Sustenaut/observability --body '{"version": 2, "rules": {}}'
```

pubrules.json's `deploy` block lists everything else it needs, and pubrules's deploy walk
checks each and makes what it can. To take it live, or bring it back in step, from a
checkout of this repository with Sustenaut/auth and Sustenaut/shared-infra checked out
beside it, on a machine on the admin tailnet, signed in to `gh` and `gcloud`:

```sh
./with-secrets ./pubdeploy walk --fulfil --server sustenaut --zones ../shared-infra/pubrules.json
```

It checks every need, prints the plan, and waits for a typed `yes`; then it makes each
missing need it can, over the admin channel (`ssh root@sustenaut`), and checks it again.
Every run can run again: what is ready is left alone. In order:

| Need | What the walk does |
|---|---|
| the namespace `observability` | the server's `sustenaut-app`, which makes it and its deploy identity |
| `gcp.workload-identity`, for `evaluator` and `page` | checks that each ServiceAccount may act as `observability-reader` through shared-infra's `services` pool; the grant is Terraform's (`infra/services-identity.tf`), so a missing one is proposed, never made. There is no key: the organization forbids them |
| `bitwarden.generated` | the page's cookie secret, `observability-cookie-secret`, made the first time and written to Bitwarden, then put in the Secret `observability-page-secrets` |
| `auth.sign-in-client` | the Secret `observability-oidc`, made on the server from the client kept there, so its secret never leaves the server |
| `k8s.manifests` | the page's network policy, `k8s/admin/network-policy.yaml` |
| the repository's secrets and deploy settings | from Bitwarden, as `pubsec app-secrets` sends them |
| `DEPLOY_OBSERVABILITY` and the rollout | the gate on, once everything before it is ready, and `deploy.yml` run and waited for |
| `service.health` | one run of the evaluator, from its CronJob, and `/healthz` |

A new key or cookie secret wants a Bitwarden token that may write: the walk asks for it
once, at a hidden prompt, and keeps it only in its process. A Secret it changes restarts
what reads it, such as the sign-in proxy.

Some needs it only checks, and says what a person does:

- **The sign-in client, the first time.** Until sustenaut.eu's client has this site, the
  need is blocked, and its fix is the command that prints a link and a code: sign in there
  as the registrant and confirm. auth.sustenaut.eu then answers with a TXT record, and the
  next `--fulfil` writes it into `../shared-infra/infra/auth-approvals.json`: open a pull
  request there, merge it, run `./with-secrets terraform -chdir=infra apply` in
  shared-infra, and walk again. Who may see the page is the `observability` column on the
  team access page, auth.sustenaut.eu/realms/team/access.
- **The `signals` tenant** in Sustenaut/storage's `tenants.json`, which lets the evaluator
  write (`k8s:observability/evaluator`), and integrations' `INGEST_SIGNALS`, whose
  `tenant` is `signals`, so the ingest pod loads what the evaluator writes. When one is
  missing, the fix is the entry to add, in storage, or in the owner's state file.
- **The `observability` tenant** there, which lets the evaluator write whether the rules ran. The
  page's pod (`k8s:observability/page`) reads both.
- **The variables** `OBSERVABILITY_DATASETS`, `OBSERVABILITY_SENDERS`, `OBSERVABILITY_SERVICES` and
  `OBSERVABILITY_THRESHOLDS`, which must be set: the walk counts an empty variable as
  missing, so with no overrides `OBSERVABILITY_THRESHOLDS` is `{"version": 2, "rules": {}}`.
- **storage itself** (`upstream`) and the site's DNS record, from shared-infra's zone.

`./pubdeploy walk` without `--fulfil` (or `pubdeploy check`) changes nothing, and
`./pubdeploy walk --offline` checks only the files. `.github/workflows/deploy-check.yml`
walks it every 30 minutes, read-only, with the deploy key, and writes the walk to
storage's `plane` tenant; it fails
when a need is missing, drift or blocked. It can't check out shared-infra, so there the
DNS record is unknown, which fails nothing.

## Working on it

```sh
make venv        # .venv from the hash-locked test requirements
make check       # everything CI runs
```

Releases are cut with pubrel: record each code change with
`pubrel add <category> "<change>"`, and a release is `pubrel prepare` and
its pull request.

## Licence

Apache-2.0.
