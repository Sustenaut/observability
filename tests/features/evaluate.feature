Feature: The evaluator

  `observability evaluate` runs every rule against BigQuery, reads the
  signals still open from observability.signals, and prints the signals
  that start and end now, one JSON line each. Here BigQuery is a local
  stand-in that runs each query on fixture rows.

  Background:
    Given a scratch directory
    And the dataset "calls_example" holds "unhealthy"
    And the environment sets "OBSERVABILITY_DATASETS" to "calls_example"
    And the environment sets "OBSERVABILITY_SENDERS" to "example: {app: always, web: always}"
    And the environment does not set "OBSERVABILITY_STORAGE_URL"
    And a service account key in "credential.json", the credential file

  Scenario: Every breach starts a signal
    When the evaluator runs at 10:30
    Then it succeeds
    And it starts "storage_errors" for "example" as warning
    And it starts "sender_silent" for "example/web" with "last_seen" "2026-11-01T10:10:30Z"
    And it starts "plugin_errors" for "example/service/github.edit-pr"
    And it starts "sender_unlisted" for "example/plan" as warning
    And it writes nothing for "storage_unreachable"
    And every signal started at 10:30 and has not ended

  Scenario: A rule with params records the thresholds it ran with in each signal it starts
    When the evaluator runs at 10:30
    Then it succeeds
    And it starts "uptime_silent" for "uptime" as critical
    And the start of "uptime_silent" for "uptime" records the thresholds "{"silent_minutes": 15}"
    And the start of "storage_errors" for "example" records no thresholds

  Scenario: A silent sender's signal says its tier and the silence it was allowed
    When the evaluator runs at 10:30
    Then it starts "sender_silent" for "example/web" with "tier" "cycle"

  Scenario: OBSERVABILITY_THRESHOLDS version 1's silence for sender_silent becomes the cycle tier's, and its severity stays the rule's
    Given the environment sets "OBSERVABILITY_THRESHOLDS" to "{"version": 1, "rules": {"sender_silent": {"silent_minutes": 15, "severity": "warning"}}}"
    When the evaluator runs at 10:30
    Then it succeeds
    And it starts "sender_silent" for "example/web" as warning

  Scenario: Version 1's longer silence for sender_silent leaves a sender quiet for less alone
    Given the environment sets "OBSERVABILITY_THRESHOLDS" to "{version: 1, rules: {sender_silent: {silent_minutes: 30}}}"
    When the evaluator runs at 10:30
    Then it succeeds
    And it writes nothing for "sender_silent" on "example/web"

  Scenario: An idle sender is silent only past its tier's nine hours
    Given the environment sets "OBSERVABILITY_SENDERS" to "example: {app: always, web: idle}"
    When the evaluator runs at 10:30
    Then it succeeds
    And it writes nothing for "sender_silent" on "example/web"

  Scenario: OBSERVABILITY_THRESHOLDS version 2 sets a tier's silence
    Given the environment sets "OBSERVABILITY_SENDERS" to "example: {app: always, web: tight}"
    And the environment sets "OBSERVABILITY_THRESHOLDS" to "{version: 2, tiers: {tight: {silent_minutes: 30}}}"
    When the evaluator runs at 10:30
    Then it succeeds
    And it writes nothing for "sender_silent" on "example/web"

  Scenario: A threshold OBSERVABILITY_THRESHOLDS raises past a silence leaves it alone
    Given the environment sets "OBSERVABILITY_THRESHOLDS" to "{version: 1, rules: {sender_silent: {silent_minutes: 30}}}"
    When the evaluator runs at 10:30
    Then it succeeds
    And it writes nothing for "sender_silent"

  Scenario: OBSERVABILITY_THRESHOLDS set to its version and no rules changes nothing
    Given the environment sets "OBSERVABILITY_THRESHOLDS" to "{"version": 1, "rules": {}}"
    When the evaluator runs at 10:30
    Then it succeeds
    And it starts "sender_silent" for "example/web" as critical

  Scenario: A breach already open is not written again
    Given the open signal "storage_errors" for "example" since 10:10
    When the evaluator runs at 10:30
    Then it succeeds
    And it writes nothing for "storage_errors"

  Scenario: An open signal no longer in breach ends, keeping its start
    Given the open signal "sender_silent" for "example/app" since 10:10
    When the evaluator runs at 10:30
    Then it ends "sender_silent" for "example/app", started at 10:10

  Scenario: A signal that has ended is not open
    Given the signal "sender_silent" for "example/gone" from 10:00 to 10:10
    When the evaluator runs at 10:30
    Then it writes nothing for "example/gone"

  Scenario: An open signal whose rule is gone ends, saying so
    Given the open signal "retired_rule" for "example" since 10:10
    When the evaluator runs at 10:30
    Then it ends "retired_rule" for "example", started at 10:10
    And its evidence says "ended_because" "the rule is gone"

  Scenario: A rule whose query fails ends nothing, and the run fails
    Given the open signal "plugin_errors" for "example/service/slack.post" since 10:10
    And BigQuery refuses queries of "calls"
    When the evaluator runs at 10:30
    Then the exit code is 1
    And stderr mentions "plugin_errors failed, so its signals stay as they were"
    And it writes nothing for "example/service/slack.post"

  Scenario: A rule that failed once is no signal yet
    Given BigQuery refuses queries of "calls"
    When the evaluator runs at 10:30
    Then the exit code is 1
    And it writes nothing for "rule_failing"

  Scenario: A query BigQuery is still running is asked after again
    Given BigQuery answers each query only on the second ask
    When the evaluator runs at 10:30
    Then it succeeds
    And it starts "storage_errors" for "example" as warning

  Scenario: A query that never finishes fails its rule
    Given BigQuery never finishes a query
    When the evaluator runs at 10:30
    Then the exit code is 2
    And stderr mentions "did not finish"

  Scenario: An answer over several pages is read whole
    Given the environment sets "OBSERVABILITY_SENDERS" to "example: {web: always, gone: always}"
    And BigQuery answers one row a page
    When the evaluator runs at 10:30
    Then it succeeds
    And it starts "sender_silent" for "example/web" with "last_seen" "2026-11-01T10:10:30Z"
    And it starts "sender_silent" for "example/gone"

  Scenario: An external_account credential, the pod's with no key, is taken through Workload Identity
    Given a file "credential.json" holding the credential of "k8s/google-credential.yaml"
    When the evaluator's warehouse is made from the credential file
    Then the result's "token" is "FederatedToken"
    And the result's "project" is "sustenaut"

  Scenario: Without a time it evaluates now
    When the evaluator runs now
    Then it succeeds

  Scenario Outline: Its configuration is checked
    Given the environment sets "<setting>" to "<value>"
    When the evaluator runs at 10:30
    Then the exit code is 2
    And stderr mentions "<message>"

    Examples:
      | setting                    | value                     | message                                         |
      | OBSERVABILITY_SENDERS      | example: [                | OBSERVABILITY_SENDERS is not YAML               |
      | OBSERVABILITY_SENDERS      | [1]                       | OBSERVABILITY_SENDERS maps each project         |
      | OBSERVABILITY_SENDERS      | elsewhere: {app: always}  | OBSERVABILITY_SENDERS names elsewhere           |
      | OBSERVABILITY_SENDERS      | example: {}               | example maps each sender prefix                 |
      | OBSERVABILITY_SENDERS      | example: {app: sometimes} | example/app is tight, idle, cycle, always or on-demand, not sometimes |
      | OBSERVABILITY_THRESHOLDS   | version: [                                                     | OBSERVABILITY_THRESHOLDS is not YAML |
      | OBSERVABILITY_THRESHOLDS   | [1]                                                            | OBSERVABILITY_THRESHOLDS is a mapping with a version and its rules |
      | OBSERVABILITY_THRESHOLDS   | {rules: {}}                                                    | OBSERVABILITY_THRESHOLDS is a mapping with a version and its rules |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rule: {}}                                         | OBSERVABILITY_THRESHOLDS version 1 has a version and rules, and no rule |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, tiers: {}}                                        | OBSERVABILITY_THRESHOLDS version 1 has a version and rules, and no tiers |
      | OBSERVABILITY_THRESHOLDS   | {version: 2, rule: {}}                                         | OBSERVABILITY_THRESHOLDS version 2 has a version and rules and tiers, and no rule |
      | OBSERVABILITY_THRESHOLDS   | {version: 3, rules: {}}                                        | OBSERVABILITY_THRESHOLDS is version 1, 2, not 3 |
      | OBSERVABILITY_THRESHOLDS   | {version: true, rules: {}}                                     | OBSERVABILITY_THRESHOLDS is version 1, 2, not True |
      | OBSERVABILITY_THRESHOLDS   | {version: 2, tiers: [tight]}                                   | OBSERVABILITY_THRESHOLDS: tiers maps each tier to its numbers |
      | OBSERVABILITY_THRESHOLDS   | {version: 2, tiers: {fast: {}}}                                | OBSERVABILITY_THRESHOLDS: the tiers are tight, idle, cycle, not fast |
      | OBSERVABILITY_THRESHOLDS   | {version: 2, tiers: {idle: 5}}                                 | the tier idle maps each of deadline_seconds, heartbeat_seconds, silent_minutes to a number |
      | OBSERVABILITY_THRESHOLDS   | {version: 2, tiers: {idle: {minutes: 5}}}                      | the tier idle has deadline_seconds, heartbeat_seconds, silent_minutes, not minutes |
      | OBSERVABILITY_THRESHOLDS   | {version: 2, tiers: {idle: {silent_minutes: 0}}}               | the tier idle's silent_minutes is a finite number above 0, not 0 |
      | OBSERVABILITY_THRESHOLDS   | {version: 2, tiers: {idle: {silent_minutes: 480}}}             | the tier idle's silent_minutes is at least its heartbeat and 7 minutes (487), not 480 |
      | OBSERVABILITY_THRESHOLDS   | {version: 2, tiers: {tight: {heartbeat_seconds: 900}}}         | the tier tight's silent_minutes is at least its heartbeat and 7 minutes (22), not 15 |
      | OBSERVABILITY_THRESHOLDS   | {version: 2, tiers: {tight: {heartbeat_seconds: 300, silent_minutes: 10}}} | the tier tight's silent_minutes is at least its heartbeat and 7 minutes (12), not 10 |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: [sender_silent]}                           | OBSERVABILITY_THRESHOLDS: rules maps each rule to its thresholds |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {quiet: {silent_minutes: 5}}}              | OBSERVABILITY_THRESHOLDS names the rule quiet, which there is not |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: 5}}                        | OBSERVABILITY_THRESHOLDS: sender_silent maps each of its params to a number |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: {minutes: 5}}}             | sender_silent has no param minutes; it has no params |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {ingest_silent: {minutes: 5}}}             | ingest_silent has no param minutes; its params are margin_minutes |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {drops: {limit: 5}}}                       | drops has no param limit; it has no params |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: {silent_minutes: soon}}}   | the tier cycle's silent_minutes is a finite number above 0, not soon |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: {silent_minutes: false}}}  | the tier cycle's silent_minutes is a finite number above 0, not False |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: {silent_minutes: .nan}}} | the tier cycle's silent_minutes is a finite number above 0, not nan |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: {silent_minutes: .inf}}} | the tier cycle's silent_minutes is a finite number above 0, not inf |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: {silent_minutes: -.inf}}} | the tier cycle's silent_minutes is a finite number above 0, not -inf |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: {silent_minutes: 0}}} | the tier cycle's silent_minutes is a finite number above 0, not 0 |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: {silent_minutes: -5}}} | the tier cycle's silent_minutes is a finite number above 0, not -5 |
      | OBSERVABILITY_THRESHOLDS   | {version: 1, rules: {sender_silent: {severity: loud}}}         | sender_silent's severity is critical, warning, info, not loud |
      | OBSERVABILITY_GOOGLE_CREDENTIAL_FILE | /nonexistent    | OBSERVABILITY_GOOGLE_CREDENTIAL_FILE is not a readable JSON file |

  Scenario Outline: A setting it needs is checked
    Given the environment does not set "<setting>"
    When the evaluator runs at 10:30
    Then the exit code is 2
    And stderr mentions "<message>"

    Examples:
      | setting                              | message                                                 |
      | OBSERVABILITY_DATASETS               | no dataset: set OBSERVABILITY_DATASETS                  |
      | OBSERVABILITY_GOOGLE_CREDENTIAL_FILE | no credential: set OBSERVABILITY_GOOGLE_CREDENTIAL_FILE |

  Scenario: A credential file that is neither kind is said
    Given a file "credential.json" holding "{"not": "a key"}"
    When the evaluator runs at 10:30
    Then the exit code is 2
    And stderr mentions "OBSERVABILITY_GOOGLE_CREDENTIAL_FILE is neither an external_account credential nor a service account's key"

  Scenario: BigQuery's answers are read by their types
    When BigQuery answers a row of every type
    Then the result is:
      | n | x   | b    | t                         | s | l      | z    |
      | 3 | 0.5 | true | 2025-11-01 12:26:40+00:00 | a | [1, 2] | null |

  Scenario: With storage, the run's signals are written to the signals tenant, one file
    Given the environment sets "OBSERVABILITY_STORAGE_URL" to "https://storage.example.test"
    When the evaluator runs at 10:30
    Then it succeeds
    And one file of 13 signals is written to inbox/signals/2026-11-01/

  Scenario: A start written but not loaded yet is open, so it isn't written again
    Given the environment sets "OBSERVABILITY_STORAGE_URL" to "https://storage.example.test"
    And the tenant holds a start of "storage_errors" for "example" at 10:28, not loaded yet
    When the evaluator runs at 10:30
    Then it succeeds
    And it writes nothing for "storage_errors"

  Scenario: An end written but not loaded yet closes the open signal, so it isn't ended twice
    Given the environment sets "OBSERVABILITY_STORAGE_URL" to "https://storage.example.test"
    And the open signal "sender_silent" for "example/app" since 10:10
    And the tenant holds an end of "sender_silent" for "example/app" started at 10:10, not loaded yet
    When the evaluator runs at 10:30
    Then it succeeds
    And it writes nothing for "sender_silent" on "example/app"

  Scenario: An end of another start leaves the open signal open
    Given the environment sets "OBSERVABILITY_STORAGE_URL" to "https://storage.example.test"
    And the open signal "sender_silent" for "example/app" since 10:10
    And the tenant holds an end of "sender_silent" for "example/app" started at 09:00, not loaded yet
    When the evaluator runs at 10:30
    Then it ends "sender_silent" for "example/app", started at 10:10

  Scenario: A file loaded between its listing and its reading is skipped
    Given the environment sets "OBSERVABILITY_STORAGE_URL" to "https://storage.example.test"
    And a file in the tenant is loaded between its listing and its reading
    When the evaluator runs at 10:30
    Then it succeeds

  Scenario: A run with nothing to say writes no file
    Given the environment sets "OBSERVABILITY_STORAGE_URL" to "https://storage.example.test"
    And the dataset "calls_fine" holds "healthy"
    And the environment sets "OBSERVABILITY_DATASETS" to "calls_fine"
    And the environment sets "OBSERVABILITY_SENDERS" to "fine: {app: always}"
    And the uptime probe found "web" up at 10:25
    And the node probe found "photos" healthy at 10:25
    When the evaluator runs at 10:30
    Then it succeeds
    And nothing is written to the tenant
    And stderr does not mention "wrote"

  Scenario: Signals storage refuses fail the run
    Given the environment sets "OBSERVABILITY_STORAGE_URL" to "https://storage.example.test"
    And storage refuses writes
    When the evaluator runs at 10:30
    Then the exit code is 1
    And stderr mentions "the signals could not be written"

  Scenario: Without the signals not loaded yet, nothing is evaluated
    Given the environment sets "OBSERVABILITY_STORAGE_URL" to "https://storage.example.test"
    And storage does not answer listings
    When the evaluator runs at 10:30
    Then the exit code is 2
    And stderr mentions "could not read the open signals"

  # A mismatch fails only at run time, as Google's STS refusing the token: the
  # evaluator's and the page's projected tokens, and the credential's audience,
  # are the services pool's provider (Sustenaut/shared-infra's services_google output).
  Scenario: The credential names the services pool's provider, and the token the pods mount
    When the credential in "k8s/google-credential.yaml" is read
    Then the result's "audience" is "//iam.googleapis.com/projects/948171295184/locations/global/workloadIdentityPools/services/providers/sustenaut-k3s"
    And the result's "credential_source.file" is "/var/run/secrets/google/token"

  Scenario: Each pod's projected token has the provider as its audience, where the credential reads it
    When the pods' Google credentials are read
    Then the result is:
      | pod       | account   | automount | audience                                                                                                     | token                         | credential_dir | credential                  |
      | evaluator | evaluator | false     | //iam.googleapis.com/projects/948171295184/locations/global/workloadIdentityPools/services/providers/sustenaut-k3s | /var/run/secrets/google/token | /etc/google    | /etc/google/credential.json |
      | page      | page      | false     | //iam.googleapis.com/projects/948171295184/locations/global/workloadIdentityPools/services/providers/sustenaut-k3s | /var/run/secrets/google/token | /etc/google    | /etc/google/credential.json |

  Rule: It says whether the rules ran, in storage's observability tenant

    Background:
      Given the environment sets "OBSERVABILITY_STORAGE_URL" to "https://storage.example.test"

    Scenario: The first run says so
      When the evaluator runs at 10:30
      Then it succeeds
      And the rules are said to have run at 10:30, and every one worked

    Scenario: A run that found what the last one did is said only after five minutes
      Given the rules ran at 10:26, and every one worked
      When the evaluator runs at 10:30
      Then it succeeds
      And nothing new is said of whether the rules ran

    Scenario: After five minutes it is said again
      Given the rules ran at 10:25, and every one worked
      When the evaluator runs at 10:30
      Then the rules are said to have run at 10:30, and every one worked

    Scenario: A rule that fails is said at once, with why
      Given the rules ran at 10:28, and every one worked
      And BigQuery refuses queries of "calls"
      When the evaluator runs at 10:30
      Then the exit code is 1
      And the rules are said to have run at 10:30, and "plugin_errors" to have failed since 10:30

    Scenario: A rule that goes on failing keeps when that began, and is a signal after ten minutes
      Given the rules ran at 10:24, and "plugin_errors" had failed since 10:20
      And BigQuery refuses queries of "calls"
      When the evaluator runs at 10:30
      Then the exit code is 1
      And the rules are said to have run at 10:30, and "plugin_errors" to have failed since 10:20
      And it starts "rule_failing" for "plugin_errors" as warning with "failing_since" "2026-11-01T10:20:00Z"
      And it writes nothing for "rule_failing" on "slow_pages"

    Scenario: The signal ends with the first run in which the rule works
      Given the rules ran at 10:28, and "plugin_errors" had failed since 10:00
      And the open signal "rule_failing" for "plugin_errors" since 10:10
      When the evaluator runs at 10:30
      Then it ends "rule_failing" for "plugin_errors", started at 10:10
      And the rules are said to have run at 10:30, and every one worked

    Scenario: Signals that could not be written are no run
      Given storage refuses writes
      When the evaluator runs at 10:30
      Then the exit code is 1
      And nothing new is said of whether the rules ran

    Scenario: The rules run even when nobody can say how the last run went
      Given the open signal "rule_failing" for "plugin_errors" since 10:10
      And storage answers no GET of whether the rules ran
      When the evaluator runs at 10:30
      Then the exit code is 1
      And stderr mentions "how the last run went could not be read"
      And it starts "storage_errors" for "example" as warning
      And it writes nothing for "rule_failing"
      And nothing new is said of whether the rules ran

    Scenario Outline: What was kept of the last run never stops the rules, and is replaced
      Given the open signal "rule_failing" for "plugin_errors" since 10:10
      And the file kept of the last run reads '<text>'
      When the evaluator runs at 10:30
      Then the exit code is 1
      And stderr mentions "how the last run went could not be read"
      And it starts "storage_errors" for "example" as warning
      And it writes nothing for "rule_failing"
      And the rules are said to have run at 10:30, and only "rule_failing" failed

      Examples:
        | text                                                                                   |
        | not json                                                                               |
        | []                                                                                     |
        | {"at": "2026-11-01T10:28:00Z", "failed": {"drops": "x"}}                               |
        | {"at": "2026-11-01T10:28:00", "failed": {}}                                            |
        | {"at": "2026-11-01T10:28:00Z"}                                                         |

    Scenario: That the rules ran could not be kept
      Given storage answers no PUT of whether the rules ran
      When the evaluator runs at 10:30
      Then the exit code is 1
      And stderr mentions "that the rules ran could not be kept"

    Scenario: What is kept of an error is one short line
      When an error of many lines is put on one
      Then the result's "start" is "no table x"
      And the result's "end" is "x…"
      And the result's "length" is "300"
      And the result's "none" is "KeyError"
