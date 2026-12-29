Feature: What the console's Health pages are told

  The console's server asks /console/health for the person looking, with that
  person's token for this service. The answer says what is wrong now, one card for
  each service, and whether that can be known at all. Here it is 10:30, BigQuery is
  fixture rows and storage a stand-in.

  Background:
    Given the services are:
      | service  | repository   | project | kind    | address                          | senders  |
      | example  | acme/example | example | service | https://example.test/healthz     | app, web |
      | releases | acme/board   | board   | service | https://release.test/healthz     |          |
      | shop     |              | home    | service | https://home.test/shop/          |          |
      | recipes  |              | home    | service | https://home.test/recipes/       | cook     |
      | house    |              | home    | node    |                                  | nuc      |
      | watcher  | acme/watcher | watcher | service |                                  |          |
      | example-two |           | example-two | service |                           |          |
      | annex    |              | example-two | service |                              |          |
    And the person asking has the role "observability"
    And the rules ran at 10:28, and every one worked

  Rule: One card for each service, the worst first

    Scenario: Several signals of one service are one problem
      Given these signals are open:
        | rule         | severity | subject        | since | evidence                              |
        | drops        | warning  | example/app    | 08:00 |                                       |
        | uptime_down  | critical | example        | 10:10 | url=https://example.test/healthz      |
        | sla_incident | critical | example        | 10:14 | kind=uptime                           |
        | need_drift   | warning  | acme/board/x/y | 09:00 |                                       |
      When the console asks for "/console/health"
      Then the answer is 200
      And the services are:
        | name     | repository   | severity | since | signals                              |
        | example  | acme/example | critical | 10:10 | uptime_down, sla_incident, drops     |
        | releases | acme/board   | warning  | 09:00 | need_drift                           |

    Scenario: What is wrong with the watching itself stands apart
      Given these signals are open:
        | rule          | severity | subject | since | evidence |
        | ingest_silent | critical | ingest  | 10:10 |          |
      When the console asks for "/console/health"
      Then there are no services
      And "watching" lists "ingest_silent of integrations"
      And it is not sure

    Scenario: A signal says what it means, what brings it back and whether it can be charted
      Given these signals are open:
        | rule  | severity | subject     | since | evidence  |
        | drops | warning  | example/app | 08:00 | sender_prefix=app |
      When the console asks for "/console/health"
      Then its first signal has:
        | field      | value                |
        | rule       | drops                |
        | title      | app loses call records |
        | subject    | example/app          |
        | started    | 2026-11-01T08:00:00Z |
        | key        | 20261101T080000Z     |
        | ended      |                      |
        | about      | example              |
        | repository | acme/example         |
        | chart      | true                 |
      And its first signal says what the rule's file does

    Scenario Outline: A title names what the subject holds
      Given these signals are open:
        | rule   | severity | subject   | since | evidence |
        | <rule> | warning  | <subject> | 10:00 |          |
      When the console asks for "/console/health"
      Then its first signal has:
        | field | value   |
        | title | <title> |

      Examples:
        | rule              | subject          | title                         |
        | node_disk_high    | tag/nuc:/data    | /data on nuc is filling up    |
        | node_service_down | tag/nuc:immich   | immich on nuc does not answer |
        | node_silent       | tag/nuc          | nuc is offline                |
        | node_silent       | odd              | odd is offline                |
        | link_dead         | acme/docs/a/b.md | Dead links in a/b.md          |

    Scenario: What ended in the last day, the newest first
      Given these signals ended:
        | rule        | severity | subject     | since | ended | evidence                         |
        | drops       | warning  | example/app | 08:00 | 08:30 |                                  |
        | uptime_down | critical | example     | 09:00 | 09:10 | url=https://example.test/healthz |
      When the console asks for "/console/health"
      Then there are no services
      And "ended" lists "uptime_down of example, drops of example"

    Scenario: A signal of a rule that is gone keeps its subject's name
      Given these signals are open:
        | rule     | severity | subject | since | evidence |
        | old_rule | warning  | thing/a/b | 10:00 |        |
      When the console asks for "/console/health"
      Then the services are:
        | name  | repository | severity | since | signals  |
        | thing/a |          | warning  | 10:00 | old_rule |

    Scenario: A title names what the evidence says, or the subject where an older signal doesn't
      Given these signals are open:
        | rule          | severity | subject     | since | evidence |
        | sender_silent | warning  | example/app | 10:00 |          |
      When the console asks for "/console/health"
      Then its first signal has:
        | field | value                 |
        | title | example/app is silent |

  Rule: Which service a signal is about

    Scenario Outline: Each kind of subject, placed
      Given these signals are open:
        | rule   | severity | subject   | since | evidence   |
        | <rule> | warning  | <subject> | 10:00 | <evidence> |
      When the console asks for "/console/health"
      Then the services are:
        | name   | repository   | severity | since | signals |
        | <name> | <repository> | warning  | 10:00 | <rule>  |

      Examples:
        | rule               | subject               | evidence                          | name               | repository   |
        | drops              | example/web           |                                   | example            | acme/example |
        | sender_unlisted    | example/new           |                                   | example            | acme/example |
        | plugin_errors      | example/app/slack     |                                   | example            | acme/example |
        | sender_silent      | home/cook             |                                   | recipes            |              |
        | sender_unlisted    | home/new              |                                   | home               |              |
        | sender_unlisted    | example_two/new       |                                   | example-two        |              |
        | sender_silent      | elsewhere/app         |                                   | elsewhere          |              |
        | sla_incident       | releases              | kind=uptime                       | releases           | acme/board   |
        | sla_incident       | house/nuc             | kind=heartbeat                    | house              |              |
        | sla_incident       | unknown               | kind=uptime                       | unknown            |              |
        | uptime_down        | release               | url=https://release.test/healthz  | releases           | acme/board   |
        | uptime_down        | release               | url=https://release.test/         | releases           | acme/board   |
        | uptime_down        | kitchen               | url=https://home.test/recipes/    | recipes            |              |
        | uptime_down        | home                  | url=https://home.test/            | home               |              |
        | uptime_down        | review                | url=https://review.test/          | review             |              |
        | uptime_down        | review                |                                   | review             |              |
        | pubrules_drift     | acme/example/main     |                                   | example            | acme/example |
        | pubrules_drift     | acme/library          |                                   | acme/library       | acme/library |
        | link_dead          | acme/docs/a/b.md      |                                   | acme/docs          | acme/docs    |
        | node_disk_high     | tag/nuc:/data         | project=home                      | house              |              |
        | node_disk_high     | tag/nuc:/data         |                                   | tag/nuc            |              |
        | fleet_run_unstarted | nightly@10:00        |                                   | convergence-engine |              |

    Scenario: With no services configured, every signal keeps its subject's name
      Given no services are configured
      And these signals are open:
        | rule  | severity | subject     | since | evidence |
        | drops | warning  | example/app | 10:00 |          |
      When the console asks for "/console/health"
      Then the services are:
        | name    | repository | severity | since | signals |
        | example |            | warning  | 10:00 | drops   |

    Scenario Outline: Services that can't be read are refused as the pod starts
      When the services are read from '<text>'
      Then it is refused, saying "OBSERVABILITY_SERVICES is not a list of services"

      Examples:
        | text           |
        | {              |
        | []             |
        | {"example": 1} |
        | {"example": {}} |

  Rule: "Nothing is wrong" is said only when it can be known

    Scenario: All is well
      When the console asks for "/console/health"
      Then there are no services
      And it is sure
      And the result's "ran" is "2026-11-01T10:28:00Z"

    Scenario: The rules have not run for ten minutes
      Given the rules ran at 10:20, and every one worked
      When the console asks for "/console/health"
      Then it is not sure
      And the result's "lately" is "False"

    Scenario: The rules never ran
      Given the rules never ran
      When the console asks for "/console/health"
      Then it is not sure
      And the result's "ran" is "None"

    Scenario: A rule could not run, so what it watches is not known
      Given the rules ran at 10:28, and "drops" had failed since 09:00
      When the console asks for "/console/health"
      Then it is not sure
      And it says that "drops" failed since 09:00

    Scenario: Storage doesn't answer: what BigQuery has is shown, as not all there is
      Given these signals are open:
        | rule  | severity | subject     | since | evidence |
        | drops | warning  | example/app | 10:00 |          |
      And storage doesn't answer
      When the console asks for "/console/health"
      Then the services are:
        | name    | repository   | severity | since | signals |
        | example | acme/example | warning  | 10:00 | drops   |
      And it is not sure
      And the result's "unanswered" is "["storage"]"

    Scenario: BigQuery doesn't answer: what waits in the inbox is shown
      Given the inbox holds the start of "drops" for "example/app" at 10:26
      And BigQuery doesn't answer
      When the console asks for "/console/health"
      Then the services are:
        | name    | repository   | severity | since | signals |
        | example | acme/example | warning  | 10:26 | drops   |
      And it is not sure
      And the result's "unanswered" is "["bigquery"]"

  Rule: What waits in the inbox counts at once

    Scenario: A signal that began and one that ended a moment ago
      Given these signals are open:
        | rule       | severity | subject     | since | evidence |
        | slow_pages | warning  | example/web | 10:00 |          |
      And the inbox holds the start of "drops" for "example/app" at 10:26
      And the inbox holds the end of "slow_pages" for "example/web" from 10:00
      When the console asks for "/console/health"
      Then the services are:
        | name    | repository   | severity | since | signals |
        | example | acme/example | warning  | 10:26 | drops   |
      And "ended" lists "slow_pages of example"

    Scenario: A signal whose start and end both wait there has only ended
      Given the inbox holds the start of "drops" for "example/app" at 10:26
      And the inbox holds the end of "drops" for "example/app" from 10:26
      When the console asks for "/console/health"
      Then there are no services
      And "ended" lists "drops of example"

    Scenario: Everyone who looks within a minute gets one answer
      When the console asks for "/console/health"
      And 59 seconds later the console asks for "/console/health/services/example"
      Then BigQuery was asked 1 time
      When 2 seconds later the console asks for "/console/health"
      Then BigQuery was asked 2 times

    Scenario: A part that didn't answer is asked again sooner
      Given storage doesn't answer
      When the console asks for "/console/health"
      And 11 seconds later the console asks for "/console/health"
      Then BigQuery was asked 2 times

  Rule: One service

    Scenario: What is open there, and what ended
      Given these signals are open:
        | rule          | severity | subject     | since | evidence |
        | drops         | warning  | example/app | 08:00 |          |
        | drops         | warning  | home/cook   | 08:00 |          |
        | ingest_silent | critical | ingest      | 10:10 |          |
      And these signals ended:
        | rule       | severity | subject     | since | ended | evidence |
        | slow_pages | warning  | example/app | 07:00 | 07:30 |          |
      When the console asks for "/console/health/services/example"
      Then the answer is 200
      And the result's "repository" is "acme/example"
      And "open" lists "drops of example"
      And "ended" lists "slow_pages of example"

    Scenario: What is wrong with the watching is there for the service that does it
      Given these signals are open:
        | rule          | severity | subject | since | evidence |
        | ingest_silent | critical | ingest  | 10:10 |          |
      When the console asks for "/console/health/services/integrations"
      Then the answer is 200
      And "open" lists "ingest_silent of integrations"
      And it is not sure

    Scenario: A service with nothing wrong
      When the console asks for "/console/health/services/shop"
      Then the answer is 200
      And "open" lists ""

    Scenario: What is no service is found by its name while a signal is about it
      Given these signals are open:
        | rule           | severity | subject      | since | evidence |
        | pubrules_drift | warning  | acme/library | 08:00 |          |
      When the console asks for "/console/health/services/acme/library"
      Then the answer is 200
      And the result's "service" is "False"
      And "open" lists "pubrules_drift of acme/library"

    Scenario: A name nothing has
      When the console asks for "/console/health/services/nobody"
      Then the answer is 404
      And the result's "refused" is "no-such-service"

    Scenario: A name nothing has, while BigQuery doesn't answer
      Given BigQuery doesn't answer
      When the console asks for "/console/health/services/nobody"
      Then the answer is 503
      And the result's "refused" is "BigQuery didn't answer, so this can't be known now. Try again in a moment."

  Rule: Whether Slack was told is said only as far as the notifier keeps it

    Scenario: What was posted, what no route posts, and what it has not told yet
      Given these signals are open:
        | rule             | severity | subject     | since | evidence |
        | drops            | warning  | example/app | 08:00 |          |
        | cold_start_share | info     | example/app | 09:00 |          |
        | slow_pages       | warning  | example/app | 10:29 |          |
      And these signals ended:
        | rule       | severity | subject     | since | ended | evidence |
        | plugin_errors | warning | example/app | 07:00 | 07:30 |          |
        | drops | warning | example/web | 06:00 | 06:30 |          |
      And the notifier dealt with:
        | rule             | subject     | since | start    | end   |
        | drops            | example/app | 08:00 | 08:04    |       |
        | cold_start_share | example/app | 09:00 | left out |       |
        | plugin_errors    | example/app | 07:00 | left out | 07:34 |
        | drops            | example/web | 06:00 | old      |       |
      When the console asks for "/console/health/services/example"
      Then Slack was told:
        | rule             | began    | ended    |
        | drops            | 08:04    |          |
        | slow_pages       | not_told |          |
        | cold_start_share | left_out |          |
        | plugin_errors    | left_out | 07:34    |
        | drops            | unknown  | not_told |
      And the result's "told" is "True"

    Scenario: What it has forgotten is not known
      Given "drops" of "example/app" began 20 days ago and ended 8 days ago
      And "slow_pages" of "example/app" began 20 days ago and ended 6 days ago
      And the notifier dealt with:
        | rule | subject | since | start | end |
      When the console asks for "/console/health/services/example"
      Then Slack was told:
        | rule       | began    | ended    |
        | slow_pages | not_told | not_told |
        | drops      | unknown  | unknown  |

    Scenario: When it can't be read, only that is unknown
      Given these signals are open:
        | rule  | severity | subject     | since | evidence |
        | drops | warning  | example/app | 08:00 |          |
      And what the notifier keeps can't be read
      When the console asks for "/console/health/services/example"
      Then Slack was told:
        | rule  | began   | ended |
        | drops | unknown |       |
      And the result's "told" is "False"
      And it is sure

    Scenario: What pages a phone is Cloud Monitoring's own critical incident
      Given these signals are open:
        | rule         | severity | subject | since | evidence    |
        | sla_incident | critical | example | 10:14 | kind=uptime |
      When the console asks for "/console/health"
      Then its first signal has:
        | field | value |
        | phone | true  |

  Rule: What a rule measured, around one signal

    Background:
      Given the dataset "calls_example" holds "unhealthy"

    Scenario: The chart of a signal
      Given these signals are open:
        | rule  | severity | subject     | since | evidence |
        | drops | warning  | example/app | 10:20 |          |
      When the console asks for "/console/health/chart?rule=drops&started=20261101T102000Z&subject=example/app"
      Then the answer is 200
      And the result's "since" is "2026-11-01T09:20:00Z"
      And the result's "until" is "2026-11-01T10:30:00Z"
      And it has points

    Scenario Outline: No such chart
      Given these signals are open:
        | rule        | severity | subject | since | evidence |
        | uptime_down | critical | example | 10:20 |          |
      When the console asks for "/console/health/chart?rule=<rule>&started=<started>&subject=example"
      Then the answer is 404

      Examples:
        | rule        | started          |
        | uptime_down | 20261101T102000Z |
        | drops       | 20261101T102000Z |
        | uptime_down | yesterday        |

    Scenario: A signal that can't be found while a part doesn't answer
      Given storage doesn't answer
      When the console asks for "/console/health/chart?rule=drops&started=20261101T102000Z&subject=example/app"
      Then the answer is 503

    Scenario: BigQuery stops answering
      Given these signals are open:
        | rule  | severity | subject     | since | evidence |
        | drops | warning  | example/app | 10:20 |          |
      When the console asks for "/console/health"
      And BigQuery stops answering
      And the console asks for "/console/health/chart?rule=drops&started=20261101T102000Z&subject=example/app"
      Then the answer is 503

  Rule: What was promised, and what was recorded

    Scenario: How soon each failure is noticed, by service
      When the console asks for "/console/health/slas"
      Then the answer is 200
      And the SLAs are:
        | name        | repository   | uptime    | back within | senders                    | outages |
        | annex       |              |           |             |                            | unknown |
        | example     | acme/example | tight 600 | 1200        | app tight 120, web tight 120 |       |
        | example-two |              |           |             |                            | unknown |
        | house       |              |           |             | nuc tight 120              | unknown |
        | recipes     |              | tight 600 | 1200        | cook tight 120             |         |
        | releases    | acme/board   | tight 600 | 1200        |                            |         |
        | shop        |              | tight 600 |             |                            |         |
        | watcher     | acme/watcher |           |             |                            | unknown |

    Scenario: Each outage once, with how long it lasted, the newest first
      Given Cloud Monitoring sent these notifications:
        | incident | service | kind      | state  | started          | ended            | sent             |
        | a        | example | uptime    | open   | 2026-10-20T10:00 |                  | 2026-10-20T10:01 |
        | a        | example | uptime    | closed | 2026-10-20T10:00 | 2026-10-20T10:12 | 2026-10-20T10:13 |
        | b        | example | uptime    | closed | 2026-10-25T08:00 | 2026-10-25T09:00 | 2026-10-25T09:01 |
        | b        | example | uptime    | open   | 2026-10-25T08:00 |                  | 2026-10-25T09:02 |
        | c        | shop    | uptime    | closed | 2026-10-26T08:00 | 2026-10-26T09:00 | 2026-10-26T09:01 |
        | d        | example | heartbeat | closed | 2026-10-27T08:00 | 2026-10-27T09:00 | 2026-10-27T09:01 |
      When the console asks for "/console/health/slas"
      Then the outages of "example" are:
        | started              | ended                | seconds |
        | 2026-10-25T08:00:00Z | 2026-10-25T09:00:00Z | 3600    |
        | 2026-10-20T10:00:00Z | 2026-10-20T10:12:00Z | 720     |

    Scenario: Incidents that overlap are one outage
      Given Cloud Monitoring sent these notifications:
        | incident | service | kind   | state  | started          | ended            | sent             |
        | a        | example | uptime | closed | 2026-10-20T10:00 | 2026-10-20T10:30 | 2026-10-20T10:31 |
        | b        | example | uptime | closed | 2026-10-20T10:05 | 2026-10-20T10:20 | 2026-10-20T10:21 |
        | c        | example | uptime | closed | 2026-10-20T10:25 | 2026-10-20T10:40 | 2026-10-20T10:41 |
      When the console asks for "/console/health/slas"
      Then the outages of "example" are:
        | started              | ended                | seconds |
        | 2026-10-20T10:00:00Z | 2026-10-20T10:40:00Z | 2400    |

    Scenario: One whose end was never said hides none after it, and is given no length
      Given Cloud Monitoring sent these notifications:
        | incident | service | kind   | state  | started          | ended            | sent             |
        | x        | example | uptime | open   | 2026-09-20T10:00 |                  | 2026-09-20T10:01 |
        | y        | example | uptime | open   | 2026-10-01T10:00 |                  | 2026-10-01T10:01 |
        | a        | example | uptime | open   | 2026-10-05T10:00 |                  | 2026-10-05T10:01 |
        | b        | example | uptime | closed | 2026-10-20T10:00 | 2026-10-20T10:10 | 2026-10-20T10:11 |
        | c        | example | uptime | closed | 2026-10-25T10:00 | 2026-10-25T10:05 | 2026-10-25T10:06 |
      When the console asks for "/console/health/slas"
      Then the outages of "example" are:
        | started              | ended                | seconds |
        | 2026-10-25T10:00:00Z | 2026-10-25T10:05:00Z | 300     |
        | 2026-10-20T10:00:00Z | 2026-10-20T10:10:00Z | 600     |
        | 2026-10-05T10:00:00Z |                      |         |
        | 2026-10-01T10:00:00Z |                      |         |

    Scenario: One that lasts counts until now, and only the 30 days count
      Given Cloud Monitoring sent these notifications:
        | incident | service | kind   | state  | started          | ended            | sent             |
        | a        | example | uptime | closed | 2026-10-01T10:00 | 2026-10-01T10:30 | 2026-10-01T10:31 |
        | b        | example | uptime | closed | 2026-10-02T10:00 | 2026-10-02T10:31 | 2026-10-02T10:32 |
        | c        | example | uptime | open   | 2026-11-01T10:20 |                  | 2026-11-01T10:21 |
      When the console asks for "/console/health/slas"
      Then the outages of "example" are:
        | started              | ended                | seconds |
        | 2026-11-01T10:20:00Z |                      | 600     |
        | 2026-10-02T10:00:00Z | 2026-10-02T10:31:00Z | 60      |

    Scenario: Each outage against the 20 minutes the service is expected back in, 10 of them to notice
      Given Cloud Monitoring sent these notifications:
        | incident | service | kind   | state  | started          | ended            | sent             |
        | a        | example | uptime | closed | 2026-10-20T10:00 | 2026-10-20T10:10 | 2026-10-20T10:11 |
        | b        | example | uptime | closed | 2026-10-21T10:00 | 2026-10-21T10:11 | 2026-10-21T10:12 |
        | c        | example | uptime | closed | 2026-10-22T10:00 | 2026-10-22T10:20 | 2026-10-22T10:21 |
        | d        | example | uptime | closed | 2026-10-23T10:00 | 2026-10-23T10:21 | 2026-10-23T10:22 |
        | e        | example | uptime | open   | 2026-10-24T10:00 |                  | 2026-10-24T10:01 |
        | f        | example | uptime | open   | 2026-11-01T10:20 |                  | 2026-11-01T10:21 |
      When the console asks for "/console/health/slas"
      Then the outages of "example" are:
        | started              | seconds | back    |
        | 2026-11-01T10:20:00Z | 600     | unknown |
        | 2026-10-24T10:00:00Z |         | unknown |
        | 2026-10-23T10:00:00Z | 1260    | missed  |
        | 2026-10-22T10:00:00Z | 1200    | unknown |
        | 2026-10-21T10:00:00Z | 660     | unknown |
        | 2026-10-20T10:00:00Z | 600     | met     |

    Scenario: One that lasts past the time is missed already, and one that began before the 30 days counts whole
      Given Cloud Monitoring sent these notifications:
        | incident | service | kind   | state  | started          | ended            | sent             |
        | a        | example | uptime | closed | 2026-10-02T10:00 | 2026-10-02T10:31 | 2026-10-02T10:32 |
        | b        | example | uptime | open   | 2026-11-01T10:09 |                  | 2026-11-01T10:10 |
      When the console asks for "/console/health/slas"
      Then the outages of "example" are:
        | started              | seconds | back    |
        | 2026-11-01T10:09:00Z | 1260    | missed  |
        | 2026-10-02T10:00:00Z | 60      | missed  |

    Scenario: A service nobody said a time for is held against none
      Given Cloud Monitoring sent these notifications:
        | incident | service | kind   | state  | started          | ended            | sent             |
        | a        | shop    | uptime | closed | 2026-10-20T10:00 | 2026-10-20T10:40 | 2026-10-20T10:41 |
      When the console asks for "/console/health/slas"
      Then the outages of "shop" are:
        | started              | seconds | back    |
        | 2026-10-20T10:00:00Z | 2400    |         |

    Scenario: Whether each site answers now, by its address and not the probe's name for it
      Given the uptime probe recorded:
        | target   | url                          | at    | up    |
        | example  | https://example.test/healthz | 10:20 | false |
        | example  | https://example.test/healthz | 10:25 | true  |
        | board    | https://release.test/healthz | 10:25 | false |
        | shop     | https://home.test/shop/      | 10:10 | true  |
        | review   | https://review.test/healthz  | 10:25 | true  |
      When the console asks for "/console/health/slas"
      Then the sites answered:
        | name     | at    | up    | detail             |
        | example  | 10:25 | true  | HTTP 200           |
        | releases | 10:25 | false | HTTP 503, not 200  |
      And "review" at "https://review.test/healthz" is probed and has no SLA

    Scenario: BigQuery doesn't answer: the promises stand, and no outage is said to be none
      Given BigQuery doesn't answer
      When the console asks for "/console/health/slas"
      Then the answer is 200
      And the outages of "example" are not known
      And it says that "bigquery" is missing

  Rule: Only the token says who asks

    Scenario Outline: A token that doesn't count
      Given the token is <token>
      When the console asks for "/console/health"
      Then the answer is <status>
      And the result's "refused" is "<reason>"

      Examples:
        | token                    | status | reason              |
        | missing                  | 401    | no-token            |
        | meant for another        | 401    | wrong-audience      |
        | another client's         | 401    | wrong-client        |
        | without the role         | 403    | needs-observability |

    Scenario: The proxy's headers say nothing here
      Given the token is missing
      When "/console/health" is asked for with X-Forwarded-Email and X-Forwarded-Groups
      Then the answer is 401

    Scenario: Outside the console's paths no token is read
      Given the token is missing
      When the console asks for "/healthz"
      Then the answer is 200

    Scenario: Every path of the console's is let through by the proxy, and no other
      When the proxy's open paths are matched
      Then the result is:
        | path                                     | open  |
        | /healthz                                 | true  |
        | /console/health                          | true  |
        | /console/health/chart                    | true  |
        | /console/health/slas                     | true  |
        | /console/health/services/example         | true  |
        | /console/health/services/acme/library    | true  |
        | /console/health/services/a/b/c           | false |
        | /console/other                           | false |
        | /trends/integrations/                    | false |
        | /signals/drops/20261101T102000Z/a        | false |
