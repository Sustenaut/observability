Feature: Rules over the facts

  Each rule is a versioned query over the facts that returns one row per
  subject in breach. Here each runs on fixture rows at 10:30, locally.

  Background:
    Given the dataset "calls_example" holds "unhealthy"
    And the dataset "calls_other" holds "other-project"
    And the senders are "example: {app: always, web: always, plan: on-demand, missing: always}"

  Scenario: An always-on sender silent for more than 10 minutes, or never seen; on-demand ones are left alone
    When the rule "sender_silent" runs at 10:30
    Then the result is:
      | subject         | last_seen |
      | example/missing |           |
      | example/web     | 10:10     |

  Scenario: A sender quiet for 8 minutes is not silent yet
    When the rule "sender_silent" runs at 10:18
    Then the result is:
      | subject         | last_seen |
      | example/missing |           |

  Scenario: Every project the ingest pod has reported nothing for, as one signal
    When the rule "ingest_silent" runs at 10:30
    Then the result is:
      | subject | projects | oldest_last_seen |
      | ingest  | other    |                  |

  Scenario Outline: An ingest pod that reports slowly is not silent before 15 minutes
    Given the ingest pod's cycles for "calls_slow" were
      | at       | storage_ok |
      | 10:00:00 | true       |
      | <last>   | true       |
    And the senders are "slow: {app: always}"
    When the rule "ingest_silent" runs at 10:30 over "calls_slow"
    Then the result is empty

    Examples:
      | last     |
      | 10:23:00 |
      | 10:17:00 |

  Scenario: An ingest pod quiet for 16 minutes is silent, for every project it has gone quiet for
    Given the ingest pod's cycles for "calls_slow" were
      | at       | storage_ok |
      | 10:14:00 | true       |
    And the ingest pod's cycles for "calls_quiet" were
      | at       | storage_ok |
      | 10:12:00 | true       |
    And the ingest pod's cycles for "calls_busy" were
      | at       | storage_ok |
      | 10:29:00 | true       |
    And the senders are "{slow: {app: always}, quiet: {app: always}, busy: {app: always}}"
    When the rule "ingest_silent" runs at 10:30 over "calls_slow" and "calls_quiet" and "calls_busy"
    Then the result is:
      | subject | projects   | oldest_last_seen |
      | ingest  | quiet,slow | 10:12            |

  Scenario: A threshold set in OBSERVABILITY_THRESHOLDS changes what a rule finds
    Given the ingest pod's cycles for "calls_slow" were
      | at       | storage_ok |
      | 10:14:00 | true       |
    And the thresholds are "{version: 1, rules: {ingest_silent: {silent_minutes: 20}}}"
    And the senders are "slow: {app: always}"
    When the rule "ingest_silent" runs at 10:30 over "calls_slow"
    Then the result is empty

  Scenario: A project with only idle senders gives the ingest pod nine hours and its margin
    Given the ingest pod's cycles for "calls_slow" were
      | at       | storage_ok |
      | 01:30:00 | true       |
    And the ingest pod's cycles for "calls_quiet" were
      | at       | storage_ok |
      | 01:20:00 | true       |
    And the senders are "{slow: {worker: idle}, quiet: {worker: idle}}"
    When the rule "ingest_silent" runs at 10:30 over "calls_slow" and "calls_quiet"
    Then the result is:
      | subject | projects | oldest_last_seen |
      | ingest  | quiet    | 01:20            |

  Scenario: A project's quickest sender sets its window
    Given the ingest pod's cycles for "calls_slow" were
      | at       | storage_ok |
      | 10:00:00 | true       |
    And the senders are "slow: {worker: idle, app: tight}"
    When the rule "ingest_silent" runs at 10:30 over "calls_slow"
    Then the result is:
      | subject | projects |
      | ingest  | slow     |

  Scenario: A project with no expected sender has the longest window, as only sweeps report on it
    Given the ingest pod's cycles for "calls_slow" were
      | at       | storage_ok |
      | 02:00:00 | true       |
    And the senders are "slow: {plan: on-demand}"
    When the rule "ingest_silent" runs at 10:30 over "calls_slow"
    Then the result is empty

  Scenario: An idle sender is silent only after nine hours
    Given the senders are "example: {app: idle, web: idle}"
    When the rule "sender_silent" runs at 10:30
    Then the result is empty

  Scenario: A cycle sender is silent after ten minutes and a tight one after fifteen, and each says its tier
    Given the senders are "example: {app: tight, web: cycle}"
    When the rule "sender_silent" runs at 10:30
    Then the result is:
      | subject     | tier  | silent_minutes | last_seen |
      | example/web | cycle | 10.0           | 10:10     |

  Scenario: A tight sender quiet for 16 minutes is silent
    Given the senders are "example: {web: tight}"
    When the rule "sender_silent" runs at 10:27
    Then the result is:
      | subject     | tier  | silent_minutes | last_seen |
      | example/web | tight | 15.0           | 10:10     |

  Scenario: A tight sender quiet for 14 minutes is not silent yet
    Given the senders are "example: {web: tight}"
    When the rule "sender_silent" runs at 10:25
    Then the result is empty

  Scenario: A tier's silence set in OBSERVABILITY_THRESHOLDS is the one sender_silent uses
    Given the senders are "example: {app: tight, web: idle}"
    And the thresholds are "{version: 2, tiers: {idle: {heartbeat_seconds: 600, silent_minutes: 17}}}"
    When the rule "sender_silent" runs at 10:30
    Then the result is:
      | subject     | tier | last_seen |
      | example/web | idle | 10:10     |

  Scenario: Storage failing one project's latest cycle is storage_errors' alone
    When the rule "storage_errors" runs at 10:30
    Then the result is:
      | subject | problems               |
      | example | storage did not answer |
    When the rule "storage_unreachable" runs at 10:30
    Then the result is empty

  Scenario: Storage failing 3 of the latest 5 cycles, across projects, is storage_unreachable
    Given the ingest pod's cycles for "calls_a" were
      | at       | storage_ok | problems               |
      | 10:12:10 | false      | storage did not answer |
      | 10:20:10 | false      | storage did not answer |
      | 10:22:10 | true       |                        |
      | 10:24:10 | false      | storage did not answer |
      | 10:26:10 | true       |                        |
      | 10:28:10 | true       |                        |
    And the ingest pod's cycles for "calls_b" were
      | at       | storage_ok | problems               |
      | 10:24:10 | false      | storage answered 503   |
      | 10:28:10 | false      | storage answered 503   |
    And the senders are "{}"
    When the rule "storage_unreachable" runs at 10:30 over "calls_a" and "calls_b"
    Then the result is:
      | subject | failed | cycles | projects | latest_failure | problems             |
      | storage | 3      | 5      | a,b      | 10:28          | storage answered 503 |

  Scenario: Storage failing 2 of the latest 5 cycles is not storage_unreachable, whatever failed before them
    Given the ingest pod's cycles for "calls_a" were
      | at       | storage_ok |
      | 10:12:10 | false      |
      | 10:14:10 | false      |
      | 10:20:10 | true       |
      | 10:22:10 | true       |
      | 10:24:10 | false      |
      | 10:26:10 | true       |
      | 10:28:10 | false      |
    And the senders are "{}"
    When the rule "storage_unreachable" runs at 10:30 over "calls_a"
    Then the result is empty
    When the rule "storage_errors" runs at 10:30 over "calls_a"
    Then the result is:
      | subject | bucket |
      | a       | 10:28  |

  Scenario: OBSERVABILITY_THRESHOLDS can make storage_unreachable stricter
    Given the ingest pod's cycles for "calls_a" were
      | at       | storage_ok |
      | 10:24:10 | false      |
      | 10:26:10 | true       |
      | 10:28:10 | false      |
    And the thresholds are "{version: 1, rules: {storage_unreachable: {failed_cycles: 2, window_cycles: 3}}}"
    And the senders are "{}"
    When the rule "storage_unreachable" runs at 10:30 over "calls_a"
    Then the result is:
      | subject | failed | cycles | projects |
      | storage | 2      | 3      | a        |

  Scenario: A file waiting more than 10 minutes, by the latest cycle
    When the rule "inbox_stale" runs at 10:30
    Then the result is:
      | subject | waiting_files | waiting_oldest_seconds |
      | example | 4             | 900                    |

  Scenario: A stale file is the newest sweep's, which a later pass on notified files doesn't hide
    Given the ingest pod's cycles for "calls_a" were
      | at       | storage_ok | inbox_files | inbox_oldest_seconds | inbox_more |
      | 10:20:10 | true       | 2           | 1800                 | false      |
      | 10:28:10 | true       | 0           |                      |            |
    And the senders are "{a: {app: tight}}"
    When the rule "inbox_stale" runs at 10:30 over "calls_a"
    Then the result is:
      | subject | bucket | waiting_files | waiting_oldest_seconds |
      | a       | 10:20  | 2             | 1800                   |

  Scenario: A pass on notified files is no sweep, however long its files have waited
    Given the ingest pod's cycles for "calls_a" were
      | at       | storage_ok | inbox_files | inbox_oldest_seconds |
      | 10:28:10 | true       | 3           | 900                  |
    And the senders are "{a: {app: tight}}"
    When the rule "inbox_stale" runs at 10:30 over "calls_a"
    Then the result is empty

  Scenario: Rejected files are the newest listing's, hours ago if the sweeps are hours apart
    Given the ingest pod's cycles for "calls_a" were
      | at       | storage_ok | rejected_files | rejected_oldest_seconds |
      | 03:00:10 | true       | 1              | 60                      |
      | 10:28:10 | true       |                |                         |
    And the senders are "{a: {app: tight}}"
    When the rule "rejected_files" runs at 10:30 over "calls_a"
    Then the result is:
      | subject | bucket | rejected_files |
      | a       | 03:00  | 1              |

  Scenario: Files that could not load
    When the rule "rejected_files" runs at 10:30
    Then the result is:
      | subject | rejected_files | rejected_oldest_seconds |
      | example | 2              | 4000                    |

  Scenario: Load jobs near the day's limit
    When the rule "load_jobs_near_limit" runs at 10:30
    Then the result is:
      | subject | jobs_today | status_jobs_today |
      | example | 1250       | 300               |

  Scenario: A sender that failed to write to storage in the last 6 minutes
    When the rule "storage_failures" runs at 10:30
    Then the result is:
      | subject     | failed_writes |
      | example/app | 1             |

  Scenario: A sender that dropped records in the last 6 minutes
    When the rule "drops" runs at 10:30
    Then the result is:
      | subject     | dropped |
      | example/app | 3       |

  Scenario: A warm sender slower than 5 seconds
    When the rule "slow_pages" runs at 10:30
    Then the result is:
      | subject     | slowest_ms |
      | example/app | 7000       |

  Scenario: More than 5% of a plugin's calls failing over 30 minutes; 4% and request totals are not counted
    When the rule "plugin_errors" runs at 10:30
    Then the result is:
      | subject                        | call_count | error_count | unavailable_count |
      | example/service/github.edit-pr | 25         | 3           | 3                 |

  Scenario: The day's share of answering windows that began cold
    When the rule "cold_start_share" runs at 10:30
    Then the result is:
      | subject     | cold_windows | windows | share |
      | example/app | 1            | 2       | 0.5   |

  # Signal integrity: rules that check the monitoring itself, not the services.

  Scenario: A sender writing the call log that OBSERVABILITY_SENDERS doesn't name is unlisted; one named, of any kind, is not
    Given the senders are "example: {app: tight, plan: on-demand}"
    When the rule "sender_unlisted" runs at 10:30 over "calls_example"
    Then the result is:
      | subject     | instances | reports | first_seen | last_seen |
      | example/web | 1         | 1       | 10:10      | 10:10     |

  Scenario: Every sender of a project the configuration doesn't name is unlisted, and the ingest pod is no sender
    When the rule "sender_unlisted" runs at 10:30
    Then the result is:
      | subject   | instances | reports |
      | other/web | 1         | 1       |

  Scenario: A deployment that took a name of its own is unlisted until the SLA block names it
    Given a fresh dataset "calls_release_controlplane" holding "empty"
    And the senders' reports for "calls_release_controlplane" were
      | sender                       | from  | to    | every |
      | app-5f6b7c8d9b-x2k4p         | 10:00 | 10:25 | 5     |
      | schryer-7d9f8c6b5d-q8w7z     | 10:00 | 10:28 | 2     |
    And the senders are "release_controlplane: {app: tight}"
    When the rule "sender_unlisted" runs at 10:30 over "calls_release_controlplane"
    Then the result is:
      | subject                      | instances | reports | first_seen | last_seen |
      | release_controlplane/schryer | 1         | 15      | 10:00      | 10:28     |
    Given the senders are "release_controlplane: {app: tight, schryer: tight}"
    When the rule "sender_unlisted" runs at 10:30 over "calls_release_controlplane"
    Then the result is empty

  Scenario: OBSERVABILITY_THRESHOLDS can leave out a sender seen fewer times than min_reports
    Given the senders are "example: {app: tight}"
    And the thresholds are "{version: 2, rules: {sender_unlisted: {min_reports: 2}}}"
    When the rule "sender_unlisted" runs at 10:30 over "calls_example"
    Then the result is empty

  Scenario: Two Deployments named app, in the namespaces release and release-schryer, writing as one sender share it
    Given a fresh dataset "calls_release_controlplane" holding "empty"
    And the senders' reports for "calls_release_controlplane" were
      | sender               | from  | to    | every |
      | app-5f6b7c8d9b-x2k4p | 10:00 | 10:25 | 5     |
      | app-7d9f8c6b5d-q8w7z | 10:00 | 10:28 | 2     |
    And the senders are "release_controlplane: {app: tight}"
    When the rule "sender_shared" runs at 10:30 over "calls_release_controlplane"
    Then the result is:
      | subject                  | deployments | generations                    | versions | longest_overlap_minutes |
      | release_controlplane/app | 2           | app-5f6b7c8d9b, app-7d9f8c6b5d | 1        | 25.0                    |

  Scenario: Once each deployment writes as a sender of its own, none is shared
    Given a fresh dataset "calls_release_controlplane" holding "empty"
    And the senders' reports for "calls_release_controlplane" were
      | sender                   | from  | to    | every |
      | app-5f6b7c8d9b-x2k4p     | 10:00 | 10:25 | 5     |
      | schryer-7d9f8c6b5d-q8w7z | 10:00 | 10:28 | 2     |
    And the senders are "release_controlplane: {app: tight, schryer: tight}"
    When the rule "sender_shared" runs at 10:30 over "calls_release_controlplane"
    Then the result is empty

  Scenario: A rollout's old and new ReplicaSets overlap for minutes, not long enough to be shared
    Given a fresh dataset "calls_rollout" holding "empty"
    And the senders' reports for "calls_rollout" were
      | sender               | from  | to    | every |
      | app-5f6b7c8d9b-x2k4p | 10:00 | 10:12 | 2     |
      | app-7d9f8c6b5d-q8w7z | 10:10 | 10:28 | 2     |
    And the senders are "rollout: {app: tight}"
    When the rule "sender_shared" runs at 10:30 over "calls_rollout"
    Then the result is empty

  Scenario: Replicas of one Deployment, one StatefulSet's pods and one Cloud Run revision's instances are one deployment each
    Given a fresh dataset "calls_replicas" holding "empty"
    And the senders' reports for "calls_replicas" were
      | sender               | from  | to    | every |
      | app-5f6b7c8d9b-x2k4p | 10:00 | 10:28 | 2     |
      | app-5f6b7c8d9b-q8w7z | 10:00 | 10:28 | 2     |
      | worker-0             | 10:00 | 10:28 | 2     |
      | worker-1             | 10:00 | 10:28 | 2     |
      | plan-00012-abc       | 10:00 | 10:28 | 2     |
    And the senders are "replicas: {app: tight, worker: tight, plan: on-demand}"
    When the rule "sender_shared" runs at 10:30 over "calls_replicas"
    Then the result is empty

  Scenario: OBSERVABILITY_THRESHOLDS can ask for a longer overlap before a sender is shared
    Given a fresh dataset "calls_release_controlplane" holding "empty"
    And the senders' reports for "calls_release_controlplane" were
      | sender               | from  | to    | every |
      | app-5f6b7c8d9b-x2k4p | 10:00 | 10:25 | 5     |
      | app-7d9f8c6b5d-q8w7z | 10:00 | 10:28 | 2     |
    And the thresholds are "{version: 2, rules: {sender_shared: {overlap_minutes: 30}}}"
    And the senders are "release_controlplane: {app: tight}"
    When the rule "sender_shared" runs at 10:30 over "calls_release_controlplane"
    Then the result is empty

  Scenario Outline: A healthy project breaks no rule
    Given a fresh dataset "calls_fine" holding "healthy"
    And the senders are "fine: {app: always}"
    When the rule "<rule>" runs at 10:30 over "calls_fine"
    Then the result is empty

    Examples:
      | rule                 |
      | sender_silent        |
      | ingest_silent        |
      | storage_unreachable  |
      | storage_errors       |
      | inbox_stale          |
      | rejected_files       |
      | load_jobs_near_limit |
      | storage_failures     |
      | drops                |
      | slow_pages           |
      | plugin_errors        |
      | cold_start_share     |
      | need_drift           |
      | drill_due            |
      | deploy_held          |
      | fleet_run_silent     |
      | fleet_run_unstarted  |
      | pubrules_drift         |
      | uptime_down          |
      | link_dead            |
      | links_unchecked      |
      | sender_unlisted      |
      | sender_shared        |
      | node_silent          |
      | node_unreadable      |
      | node_alert           |
      | node_alert_warning   |
      | node_disk_high       |
      | node_stamp_stale     |
      | node_service_down    |

  Scenario: A need that left ready is drift until a walk finds it ready again
    Given the convergence engine's walks found
      | walk  | repository          | need                    | state   |
      | 09:00 | Sustenaut/notifier  | k8s.secret:slack        | ready   |
      | 09:30 | Sustenaut/notifier  | k8s.secret:slack        | missing |
      | 10:00 | Sustenaut/notifier  | k8s.secret:slack        | missing |
      | 09:30 | Sustenaut/notifier  | github.gate:DEPLOY      | ready   |
      | 10:00 | Sustenaut/notifier  | github.gate:DEPLOY      | ready   |
      | 09:30 | Sustenaut/auth      | bitwarden.secret:a      | ready   |
      | 10:00 | Sustenaut/auth      | bitwarden.secret:a      | unknown |
      | 09:30 | Sustenaut/auth      | dns.site:auth           | missing |
      | 10:00 | Sustenaut/auth      | dns.site:auth           | missing |
      | 09:00 | Sustenaut/auth      | k8s.secret:oidc         | ready   |
      | 09:30 | Sustenaut/auth      | k8s.secret:oidc         | drift   |
      | 10:00 | Sustenaut/auth      | k8s.secret:oidc         | ready   |
      | 09:30 | Sustenaut/auth      | github.secret:KEY       | drift   |
      | 10:00 | Sustenaut/auth      | github.secret:KEY       | drift   |
      | 09:30 | Sustenaut/auth      | upstream:storage        | ready   |
      | 10:00 | Sustenaut/auth      | upstream:storage        | blocked |
    When the rule "need_drift" runs at 10:30
    Then the result is:
      | subject                                        | state   | found_at | ready_at | page                                                      |
      | Sustenaut/auth/auth/github.secret:KEY          | drift   | 10:00    |          | https://convergence.sustenaut.eu/services/Sustenaut/auth     |
      | Sustenaut/auth/auth/upstream:storage           | blocked | 10:00    | 09:30    | https://convergence.sustenaut.eu/services/Sustenaut/auth     |
      | Sustenaut/notifier/notifier/k8s.secret:slack   | missing | 10:00    | 09:00    | https://convergence.sustenaut.eu/services/Sustenaut/notifier |

  Scenario Outline: A backup whose drill failed or is late is told as that, not as a need to heal: <rule>
    Given the convergence engine's walks found
      | walk  | repository          | need             | type     | state |
      | 09:00 | Sustenaut/auth      | drill:postgres   | pg.drill | ready |
      | 09:30 | Sustenaut/auth      | drill:postgres   | pg.drill | drift |
      | 10:00 | Sustenaut/auth      | drill:postgres   | pg.drill | drift |
      | 09:30 | Sustenaut/estimate  | drill:postgres   | pg.drill | drift |
      | 10:00 | Sustenaut/estimate  | drill:postgres   | pg.drill | ready |
      | 10:00 | Sustenaut/auth      | k8s.secret:oidc  | k8s.secret | drift |
    When the rule "<rule>" runs at 10:30
    Then the result is:
      | subject   | state | found_at |
      | <subject> | drift | 10:00    |

    Examples:
      | rule       | subject                             |
      | drill_due  | Sustenaut/auth/auth/drill:postgres  |
      | need_drift | Sustenaut/auth/auth/k8s.secret:oidc |

  Scenario: A service held at an earlier version for longer than held_minutes is told, by when it went back first
    Given the convergence engine's walks found
      | walk  | repository        | need        | type        | state | name    |
      | 09:00 | Sustenaut/shop    | hold:deploy | deploy.hold | ready |         |
      | 09:30 | Sustenaut/shop    | hold:deploy | deploy.hold | drift | ccccccc |
      | 10:00 | Sustenaut/shop    | hold:deploy | deploy.hold | drift | bbbbbbb |
      | 10:30 | Sustenaut/shop    | hold:deploy | deploy.hold | drift | bbbbbbb |
      | 09:00 | Sustenaut/till    | hold:deploy | deploy.hold | drift | aaaaaaa |
      | 10:30 | Sustenaut/till    | hold:deploy | deploy.hold | ready |         |
    And the thresholds are "{version: 2, rules: {deploy_held: {held_minutes: 60}}}"
    When the rule "deploy_held" runs at 10:31
    Then the result is:
      | subject             | version | held_since |
      | Sustenaut/shop/shop | bbbbbbb | 09:30      |

  Scenario Outline: A hold that is <what> is not told: <rule>
    Given the convergence engine's walks found
      | walk  | repository     | need        | type        | state   | name    |
      | 09:00 | Sustenaut/shop | hold:deploy | deploy.hold | <first> | ccccccc |
      | 10:00 | Sustenaut/shop | hold:deploy | deploy.hold | <then>  | ccccccc |
    And the thresholds are "{version: 2, rules: {deploy_held: {held_minutes: <minutes>}}}"
    When the rule "<rule>" runs at 10:15
    Then the result is empty

    Examples:
      | what           | first   | then    | minutes | rule        |
      | not known      | unknown | unknown | 10      | deploy_held |
      | young          | drift   | drift   | 120     | deploy_held |
      | over           | drift   | ready   | 10      | deploy_held |
      | another rule's | drift   | drift   | 10      | need_drift  |

  Scenario: A state repository whose fleet runs the engine has not looked at for 120 minutes is silent
    Given the convergence engine said of its fleet runs
      | at    | kind  | run      | state_repository        | slot  | start_kind | state   |
      | 06:00 | look  | nightly  | Sustenaut/release-state | +1 02:41 |         |         |
      | 06:30 | look  | security | Sustenaut/release-state | 12:00 |            |         |
      | 09:00 | start | nightly  | Sustenaut/release-state |       | person     | success |
      | 08:00 | look  | nightly  | Example/release-state   | +1 02:41 |         |         |
      | 10:00 | look  | nightly  | Example/release-state   | +1 02:41 |         |         |
    When the rule "fleet_run_silent" runs at 10:30
    Then the result is:
      | subject                 | last_look | runs              | page                                        |
      | Sustenaut/release-state | 06:30     | nightly, security | https://convergence.sustenaut.eu/fleet-runs |

  Scenario: A time skipped, lost, or refused until its lateness ran out went unstarted; one started, or still within its lateness, did not
    Given the convergence engine said of its fleet runs
      | at    | kind  | run     | slot  | start_kind | state       | why                                       | github_run |
      | 02:41 | start | nightly | 02:41 | time       | not-started | github.app-token mint-in-app: HTTP 422    |            |
      | 02:42 | start | nightly | 02:41 | time       | not-started | github.app-token mint-in-app: HTTP 422    |            |
      | 02:43 | start | nightly | 02:41 | time       | not-started | github.app-token mint-in-app: HTTP 422    |            |
      | 06:01 | start | sweep   | 05:00 | skip       | skipped     | no start within 60 minutes of 05:00       |            |
      | 03:01 | start | weekly  | 03:00 | time       | dispatched  |                                           |            |
      | 03:11 | start | weekly  | 03:00 | time       | lost        | no run of it found on GitHub              |            |
      | 04:00 | start | updates | 04:00 | time       | not-started | GitHub said 502                           |            |
      | 04:01 | start | updates | 04:00 | time       | in_progress |                                           | 77         |
      | 05:00 | start | updates | 04:00 | time       | success     |                                           | 77         |
      | 10:00 | start | late    | 10:00 | time       | not-started | GitHub said 502                           |            |
    When the rule "fleet_run_unstarted" runs at 10:30
    Then the result is:
      | subject                    | run     | slot  | state       | why                                    | github_run |
      | nightly@2026-11-01T02:41:00Z | nightly | 02:41 | not-started | github.app-token mint-in-app: HTTP 422 | 0          |
      | sweep@2026-11-01T05:00:00Z   | sweep   | 05:00 | skipped     | no start within 60 minutes of 05:00    | 0          |
      | weekly@2026-11-01T03:00:00Z  | weekly  | 03:00 | lost        | no run of it found on GitHub           | 0          |

  Scenario: A time the engine announced and never started went unstarted; a moved, removed or started one did not
    Given the convergence engine said of its fleet runs
      | at    | kind  | run      | slot     | start_kind | state      |
      | 02:00 | look  | nightly  | 02:41    |            |            |
      | 04:00 | look  | nightly  | +1 02:41 |            |            |
      | 02:00 | look  | weekly   | 03:00    |            |            |
      | 02:30 | start | weekly   |          | person     | success    |
      | 02:35 | start | weekly   |          | change     | success    |
      | 05:00 | look  | weekly   | +1 03:00 |            |            |
      | 01:00 | look  | moved    | 02:41    |            |            |
      | 02:00 | look  | moved    | 03:10    |            |            |
      | 03:10 | start | moved    | 03:10    | time       | success    |
      | 05:00 | look  | moved    | +1 03:10 |            |            |
      | 01:00 | look  | removed  | 02:41    |            |            |
      | 02:00 | look  | started  | 02:41    |            |            |
      | 02:41 | start | started  | 02:41    | time       | success    |
      | 05:00 | look  | started  | +1 02:41 |            |            |
    When the rule "fleet_run_unstarted" runs at 10:30
    Then the result is:
      | subject                      | run     | slot  | state         | why                                                       |
      | nightly@2026-11-01T02:41:00Z | nightly | 02:41 | never started | the engine announced this time and started nothing for it |
      | weekly@2026-11-01T03:00:00Z  | weekly  | 03:00 | never started | the engine announced this time and started nothing for it |

  Scenario: A missed time a person or a change then started is no longer unstarted
    Given the convergence engine said of its fleet runs
      | at    | kind  | run      | slot  | start_kind | state       | why                                    |
      | 02:41 | start | nightly  | 02:41 | time       | not-started | github.app-token mint-in-app: HTTP 422 |
      | 02:42 | start | nightly  | 02:41 | time       | not-started | github.app-token mint-in-app: HTTP 422 |
      | 02:43 | start | nightly  | 02:41 | time       | not-started | github.app-token mint-in-app: HTTP 422 |
      | 04:49 | start | nightly  |       | person     | success     |                                        |
      | 03:01 | start | security | 03:00 | time       | dispatched  |                                        |
      | 03:11 | start | security | 03:00 | time       | lost        | no run of it found on GitHub           |
      | 04:00 | start | security |       | change     | in_progress |                                        |
      | 03:01 | start | updates  | 03:00 | time       | dispatched  |                                        |
      | 03:11 | start | updates  | 03:00 | time       | lost        | no run of it found on GitHub           |
      | 04:00 | start | updates  |       | person     | not-started | GitHub said 502                        |
    When the rule "fleet_run_unstarted" runs at 10:30
    Then the result is:
      | subject                     | run     | state |
      | updates@2026-11-01T03:00:00Z | updates | lost  |

  Scenario: Who pressed Run now never reaches a signal: the fact does not read it
    Given the convergence engine said of its fleet runs
      | at    | kind  | run     | slot  | start_kind | state       |
      | 02:41 | start | nightly | 02:41 | person     | not-started |
    When the fact "fleet_runs" is read at 10:30
    Then its rows have no column "by"
    And no value of its rows is "ops@example.com"

  Scenario: No look, no silence
    Given the convergence engine said of its fleet runs
      | at | kind | run |
    When the rule "fleet_run_silent" runs at 10:30
    Then the result is empty

  Scenario: A check failing in the latest night opens a signal, and the next night's pass ends it
    Given the nightly checks found
      | night | repository           | check | status  | pinned | latest | fix                                               | run_url |
      | 08:00 | Sustenaut/pubhost    | pin   | fail    | 0.35.1 | 0.37.0 | `git latest && ./pubrules bump`, then open its PR   |         |
      | 09:00 | Sustenaut/pubhost    | pin   | fail    | 0.35.1 | 0.37.0 | `git latest && ./pubrules bump`, then open its PR   |         |
      | 08:00 | Sustenaut/pubtheme   | sync  | fail    | 0.37.0 | 0.37.0 | `git latest && ./pubrules sync`, then open its PR   | https://github.com/run/7 |
      | 09:00 | Sustenaut/pubtheme   | sync  | pass    | 0.37.0 | 0.37.0 |                                                   | https://github.com/run/8 |
      | 09:00 | Sustenaut/pubtheme   | pin   | pass    | 0.37.0 | 0.37.0 |                                                   |         |
      | 09:00 | Sustenaut/docs       | pin   | unknown |        | 0.37.0 |                                                   |         |
      | 09:00 | Sustenaut/ui         | sync  | fail    | 0.37.0 | 0.37.0 | `git latest && ./pubrules sync`, then open its PR   | https://github.com/run/9 |
    When the rule "pubrules_drift" runs at 10:30
    Then the result is:
      | subject                | check | status | pinned | latest | fix                                             | run_url                  |
      | Sustenaut/pubhost/pin  | pin   | fail   | 0.35.1 | 0.37.0 | `git latest && ./pubrules bump`, then open its PR |                          |
      | Sustenaut/ui/sync      | sync  | fail   | 0.37.0 | 0.37.0 | `git latest && ./pubrules sync`, then open its PR | https://github.com/run/9 |

  Scenario: Each open SLA incident is a signal, a sender's under its sender_silent subject and a site's under its service
    Given Cloud Monitoring sent the incidents
      | at    | incident | state  | started | service              | sender | kind      |
      | 09:00 | i-1      | open   | 09:00   | release-controlplane | app    | heartbeat |
      | 10:00 | i-2      | open   | 10:00   | visit-ee             | none   | uptime    |
    When the rule "sla_incident" runs at 10:30
    Then the result is:
      | subject                  | incident_id | kind      | tier  | severity | started_at |
      | release_controlplane/app | i-1         | heartbeat | tight | CRITICAL | 09:00      |
      | visit-ee                 | i-2         | uptime    | tight | CRITICAL | 10:00      |

  Scenario: An incident Cloud Monitoring closed is no longer a signal
    Given Cloud Monitoring sent the incidents
      | at    | incident | state  | started | service | sender | kind      |
      | 09:00 | i-1      | open   | 09:00   | notifier| e2e    | heartbeat |
      | 10:20 | i-1      | closed | 09:00   | notifier| e2e    | heartbeat |
      | 10:00 | i-2      | open   | 10:00   | notifier| e2e    | heartbeat |
    When the rule "sla_incident" runs at 10:30
    Then the result is:
      | subject      | incident_id |
      | notifier/e2e | i-2         |

  Scenario: A less than critical incident is sla_incident_warning's, not sla_incident's
    Given Cloud Monitoring sent the incidents
      | at    | incident | state | started | service | sender | kind   | severity |
      | 10:00 | i-1      | open  | 10:00   | site    | none   | uptime | WARNING  |
    When the rule "sla_incident" runs at 10:30
    Then the result is empty
    When the rule "sla_incident_warning" runs at 10:30
    Then the result is:
      | subject | severity |
      | site    | WARNING  |

  Scenario: No incident, no signal
    Given Cloud Monitoring sent the incidents
      | at | incident | state | started | service | sender | kind |
    When the rule "sla_incident" runs at 10:30
    Then the result is empty

  Scenario: A site whose latest two probes failed is down, and one that answers again is not
    Given the uptime probe recorded
      | at    | target | up    | detail             |
      | 10:10 | web    | true  |                    |
      | 10:15 | web    | false | HTTP 503, not 200  |
      | 10:20 | web    | false | no answer: timed out |
      | 10:10 | api    | false |                    |
      | 10:15 | api    | false |                    |
      | 10:20 | api    | true  |                    |
      | 10:15 | docs   | true  |                    |
      | 10:20 | docs   | false |                    |
      | 10:20 | new    | false |                    |
    When the rule "uptime_down" runs at 10:22
    Then the result is:
      | subject | url                     | detail               | failing_since       |
      | web     | https://web.test/healthz | no answer: timed out | 10:15         |

  Scenario: Three failed runs in a row, when the thresholds ask for three
    Given the uptime probe recorded
      | at    | target | up    |
      | 10:10 | web    | true  |
      | 10:15 | web    | false |
      | 10:20 | web    | false |
      | 10:05 | api    | false |
      | 10:10 | api    | false |
      | 10:15 | api    | false |
    And the thresholds are "{version: 1, rules: {uptime_down: {failed_runs: 3}}}"
    When the rule "uptime_down" runs at 10:22
    Then the result is:
      | subject |
      | api     |

  Scenario: A probe that records nothing for more than 15 minutes is silent
    Given the uptime probe recorded
      | at    | target | up   |
      | 10:00 | web    | true |
      | 10:05 | web    | true |
    When the rule "uptime_silent" runs at 10:21
    Then the result is:
      | subject | last_probed_at      |
      | uptime  | 10:05          |

  Scenario: A probe that recorded within 15 minutes is not silent
    Given the uptime probe recorded
      | at    | target | up    |
      | 10:10 | web    | false |
    When the rule "uptime_silent" runs at 10:21
    Then the result is empty

  Scenario: A probe never seen is silent
    When the rule "uptime_silent" runs at 10:21
    Then the result is:
      | subject | last_probed_at |
      | uptime  |                |

  Scenario: A doc's links failing three nights in a row is a dead link, until a night passes
    Given the nightly link checks found
      | night | doc                     | status    | findings                          | run_url                  |
      | 01:00 | fact-checks/whale       | failed    | whale.md:4: https://x.example: HTTP 404 |                    |
      | 02:00 | fact-checks/whale       | failed    | whale.md:4: https://x.example: HTTP 404 |                    |
      | 03:00 | fact-checks/whale       | failed    | whale.md:4: https://x.example: HTTP 404 | https://github.com/run/3 |
      | 01:00 | job-applications/cv     | failed    | cv.md:2: https://y.example: HTTP 410    |                    |
      | 02:00 | job-applications/cv     | failed    | cv.md:2: https://y.example: HTTP 410    |                    |
      | 03:00 | job-applications/cv     | passed    |                                   |                          |
      | 02:00 | job-applications/letter | failed    | letter.md:1: https://z.example: HTTP 404 |                   |
      | 03:00 | job-applications/letter | failed    | letter.md:1: https://z.example: HTTP 404 |                   |
      | 01:00 | job-applications/acme   | unchecked |                                   |                          |
      | 02:00 | job-applications/acme   | failed    | acme.md:1: https://w.example: HTTP 404  |                    |
      | 03:00 | job-applications/acme   | failed    | acme.md:1: https://w.example: HTTP 404  |                    |
    When the rule "link_dead" runs at 10:30
    Then the result is:
      | subject                        | findings                                | run_url                  |
      | Sustenaut/docs/fact-checks/whale | whale.md:4: https://x.example: HTTP 404 | https://github.com/run/3 |

  Scenario: A doc's links left unchecked three nights in a row is a home node to attach or mend
    Given the nightly link checks found
      | night | doc                 | status    | notes                         |
      | 01:00 | fact-checks/whale   | unchecked | no egress attached            |
      | 02:00 | fact-checks/whale   | unchecked | no egress attached            |
      | 03:00 | fact-checks/whale   | unchecked | exit unavailable: offline     |
      | 01:00 | job-applications/cv | unchecked | exit unavailable: offline     |
      | 02:00 | job-applications/cv | unchecked | exit unavailable: offline     |
      | 03:00 | job-applications/cv | passed    | tried through the egress of n |
    When the rule "links_unchecked" runs at 10:30
    Then the result is:
      | subject                          | notes                     | run_url |
      | Sustenaut/docs/fact-checks/whale | exit unavailable: offline |         |

  Scenario: Spelling's rows are not links'
    Given the nightly link checks found
      | night | doc               | checker  | status |
      | 01:00 | fact-checks/whale | spelling | failed |
      | 02:00 | fact-checks/whale | spelling | failed |
      | 03:00 | fact-checks/whale | spelling | failed |
    When the rule "link_dead" runs at 10:30
    Then the result is empty

  Scenario: No night, no drift
    Given the nightly checks found
      | night | repository | check | status |
    When the rule "pubrules_drift" runs at 10:30
    Then the result is empty

  Scenario: No walk, no drift
    Given the convergence engine's walks found
      | walk  | repository          | need             | state   |
    When the rule "need_drift" runs at 10:30
    Then the result is empty

  Scenario: With no always-on sender, none is silent
    Given the senders are "example: {plan: on-demand}"
    When the rule "sender_silent" runs at 10:30
    Then the result is empty

  Scenario: Every column a title names is one its query gives
    When the rules' titles are held against their columns
    Then the result is "every one is there"

  Scenario Outline: A rule file that is wrong is refused
    When a rule file "<name>" reads "<yaml>"
    Then it is refused, saying "<message>"

    Examples:
      | name  | yaml                                                                                                   | message                                                   |
      | r     | [1]                                                                                                    | r.yaml: a rule is a mapping                               |
      | r     | {id: r, version: 1}                                                                                    | r.yaml: no about, lookback_minutes, query, restore, severity, summary, title     |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, owner: me}              | r.yaml: no setting owner                                  |
      | r     | {id: other, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q}                     | r.yaml: its id is other                                   |
      | r     | {id: r, version: 1, severity: loud, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q}                         | r.yaml: severity is critical, warning, info, not loud     |
      | r    | {id: r, version: 1, severity: info, title: t, summary: s, about: thing, restore: r, lookback_minutes: 5, query: q} | r.yaml: about is sender, service, site, incident, repository, need, doc, fleet, node, watching, not thing |
      | r    | {id: r, version: 1, severity: info, title: t, summary: s, about: fleet, restore: r, lookback_minutes: 5, query: q} | r.yaml: a rule about fleet or watching, and no other, names its service |
      | r    | {id: r, version: 1, severity: info, title: t, summary: s, about: watching, service: 1, restore: r, lookback_minutes: 5, query: q} | r.yaml: a rule about fleet or watching, and no other, names its service |
      | r    | {id: r, version: 1, severity: info, title: t, summary: s, about: node, service: a, restore: r, lookback_minutes: 5, query: q} | r.yaml: a rule about fleet or watching, and no other, names its service |
      | r    | {id: r, version: 1, severity: info, title: '{gone} is down', summary: s, about: node, restore: r, lookback_minutes: 5, query: q} | r.yaml: its title names gone, which its query doesn't give |
      | r    | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: '', lookback_minutes: 5, query: q} | r.yaml: restore says in words what brings its subject back |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 1, query: q}                         | r.yaml: lookback_minutes is a whole number of minutes     |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT * FROM {{fact:nope}}'} | r.yaml: there is no fact nope                         |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{later}}'}        | r.yaml: there is no {{later}}                             |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, trend: {label: l}}      | r.yaml: a trend has label, query, threshold               |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, trend: [1]}             | r.yaml: a trend has label, query, threshold               |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, trend: {label: l, threshold: high, query: q}} | r.yaml: a trend's threshold high is not among its params |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, trend: {label: l, threshold: true, query: q}} | r.yaml: a trend's threshold is a number, or one of its params |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, trend: {label: l, threshold: 1, query: 'SELECT {{later}}'}} | r.yaml: there is no {{later}} |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{fact:Calls}}'}    | r.yaml: there is no {{fact:Calls}}                        |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{param:limit}}'}   | r.yaml: {{param:limit}} is not among its params           |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{param:Limit}}', params: {limit: 1}} | r.yaml: there is no {{param:Limit}} |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, params: {limit: 1}}      | r.yaml: no query uses the param limit                     |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, params: [1]}             | r.yaml: params maps each name to a number                 |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, params: {Limit: 1}}      | r.yaml: a param's name is lowercase letters and underscores, not Limit |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, params: {limit: ten}}    | r.yaml: the param limit is a finite number above 0, not ten |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: q, params: {limit: true}}   | r.yaml: the param limit is a finite number above 0, not True |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{param:limit}}', params: {limit: .nan}} | r.yaml: the param limit is a finite number above 0, not nan |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{param:limit}}', params: {limit: .inf}} | r.yaml: the param limit is a finite number above 0, not inf |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{param:limit}}', params: {limit: -.inf}} | r.yaml: the param limit is a finite number above 0, not -inf |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{param:limit}}', params: {limit: 0}} | r.yaml: the param limit is a finite number above 0, not 0 |
      | r     | {id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{param:limit}}', params: {limit: -1}} | r.yaml: the param limit is a finite number above 0, not -1 |

  Scenario: A rule's params fill its query, and a trend's threshold may be one of them
    When a rule file "r" reads "{id: r, version: 1, severity: info, title: t, summary: s, about: node, restore: r, lookback_minutes: 5, query: 'SELECT {{param:limit}} AS a, {{param:share}} AS b', params: {limit: 10, share: 0.25}, trend: {label: l, threshold: limit, query: 'SELECT {{param:share}} AS value'}}"
    Then it is not refused
    When the rule file "r" is rendered with the thresholds "{limit: 12}"
    Then the result is:
      """
      {"query": "SELECT 12 AS a, 0.25 AS b", "trend": "SELECT 0.25 AS value", "threshold": 12.0}
      """

  Scenario: The rules are listed with their versions and severities
    When the rules are listed
    Then it succeeds
    And it prints "sender_silent	version 3	critical"
    And it prints "storage_errors	version 1	warning"
    And it prints "cold_start_share	version 1	info"

  Scenario: A node offline in the probe's latest two passes is silent; one offline once, or back online, is not
    Given the node probe recorded
      | at    | node         | online |
      | 10:10 | photos       | true   |
      | 10:15 | photos       | false  |
      | 10:20 | photos       | false  |
      | 10:15 | viewer-un65u | false  |
      | 10:20 | viewer-un65u | true   |
      | 10:15 | schryer-home | true   |
      | 10:20 | schryer-home | false  |
    When the rule "node_silent" runs at 10:22
    Then the result is:
      | subject           | project    | offline_since |
      | schryer-eu/photos | schryer-eu | 10:15         |

  Scenario: A node online whose Netdata the probe couldn't read twice is unreadable; an offline one is node_silent's
    Given the node probe recorded
      | at    | node         | online | netdata_ok | netdata_error |
      | 10:15 | photos       | true   | false      | timed out     |
      | 10:20 | photos       | true   | false      | timed out     |
      | 10:15 | schryer-home | false  | false      | offline       |
      | 10:20 | schryer-home | false  | false      | offline       |
      | 10:15 | viewer-un65u | true   | false      | timed out     |
      | 10:20 | viewer-un65u | true   | true       |               |
    When the rule "node_unreadable" runs at 10:22
    Then the result is:
      | subject           | netdata_error |
      | schryer-eu/photos | timed out     |

  Scenario: The node probe recording nothing for 16 minutes is silent; 10 minutes is not
    Given the node probe recorded
      | at    | node   |
      | 10:04 | photos |
    When the rule "node_probe_silent" runs at 10:20
    Then the result is:
      | subject    |
      | node-probe |
    When the rule "node_probe_silent" runs at 10:14
    Then the result is empty

  Scenario: Netdata's alarms raised in the latest pass, CRITICAL apart from WARNING, one signal per alarm
    Given the node probe checked
      | at    | node   | kind  | name             | value | status   |
      | 10:15 | photos | alarm | ram_in_use       | 95    | CRITICAL |
      | 10:20 | photos | alarm | disk_space_usage | 91.2  | CRITICAL |
      | 10:20 | photos | alarm | cpu_temp         | 81    | WARNING  |
      | 10:20 | photos | disk  | /                | 91.2  |          |
    When the rule "node_alert" runs at 10:22
    Then the result is:
      | subject                            | value |
      | schryer-eu/photos/disk_space_usage | 91.2  |
    When the rule "node_alert_warning" runs at 10:22
    Then the result is:
      | subject                    |
      | schryer-eu/photos/cpu_temp |

  Scenario: A mount at 85% or more in the latest pass is high, and the thresholds can move it
    Given the node probe checked
      | at    | node   | kind | name | value |
      | 10:15 | photos | disk | /mnt | 99    |
      | 10:20 | photos | disk | /    | 85    |
      | 10:20 | photos | disk | /mnt | 25    |
    When the rule "node_disk_high" runs at 10:22
    Then the result is:
      | subject             | used_percent |
      | schryer-eu/photos:/ | 85.0         |
    Given the thresholds are "{version: 2, rules: {node_disk_high: {used_percent: 90}}}"
    When the rule "node_disk_high" runs at 10:22
    Then the result is empty

  Scenario: A stamp older than its own limit is stale
    Given the node probe checked
      | at    | node   | kind  | name       | value | limit_value |
      | 10:20 | photos | stamp | backup     | 2200  | 2160        |
      | 10:20 | photos | stamp | prune      | 600   | 2160        |
      | 10:20 | photos | stamp | heal-links | 31    | 30          |
    When the rule "node_stamp_stale" runs at 10:22
    Then the result is:
      | subject                       | age_minutes | limit_minutes |
      | schryer-eu/photos:backup      | 2200.0      | 2160.0        |
      | schryer-eu/photos:heal-links  | 31.0        | 30.0          |

  Scenario: A local HTTP check failing in the latest two passes is down; once is not yet
    Given the node probe checked
      | at    | node   | kind | name   | value |
      | 10:15 | photos | http | immich | 0     |
      | 10:20 | photos | http | immich | 0     |
      | 10:15 | other  | http | immich | 1     |
      | 10:20 | other  | http | immich | 0     |
    When the rule "node_service_down" runs at 10:22
    Then the result is:
      | subject                  | failing_since |
      | schryer-eu/photos:immich | 10:15         |
