Feature: The node probe

  From the cluster, through its tailscale sidecar, the node probe reads which
  watched nodes are online (the sidecar's tailnet status) and each online
  node's Netdata (its raised alarms and the charts NODE_PROBE allows). Each pass
  appends a row per node to node_probes and a row per check to node_checks, and
  writes the heartbeat for itself and for every node that passed its paging
  checks, so a node's absence pages. Netdata's answers here are hand-written
  from its API documentation, not recorded.

  Background:
    Given a scratch directory
    And the environment sets "NODE_PROBE" to "{"tags": {"schryer-eu": "schryer-eu", "home-node": "schryer-eu"}, "filter": "disk_space.* filecheck_* httpcheck_*", "stamps": [{"name": "backup", "chart": "filecheck_stamps.file_mtime_ago", "dimension": "backup", "max_age_minutes": 2160}], "http": [{"name": "immich", "chart": "httpcheck_immich.status", "dimension": "success"}]}"
    And the environment sets "NODE_PROBE_DATASET" to "example.observability"
    And the tailnet status lists
      | node         | tags                 | online | last_seen            |
      | photos       | schryer-eu           | true   |                      |
      | viewer-un65u | home-node,egress     | true   |                      |
      | laptop       |                      | true   |                      |
      | schryer-home | home-node,egress     | false  | 2026-12-08T11:01:00Z |
    And the token server gives the token "ya29.test"
    And BigQuery takes every node row
    And Cloud Monitoring takes every heartbeat

  Scenario: Every watched node is recorded, its checks too, and each healthy one beats as itself
    Given "photos" Netdata answers with the hand-written "netdata-photos" and no alarm
    And "viewer-un65u" Netdata answers with the hand-written "netdata-viewer" and no alarm
    When I run "python3 -m observability.nodes --once --timeout 1"
    Then it succeeds
    And it prints "ok	schryer-eu/photos	4 checks"
    And it prints "ok	home-node/viewer-un65u	1 checks"
    And it prints "offline	home-node/schryer-home	0 checks"
    And it prints "nodes: recorded 3 nodes and 5 checks in example.observability"
    And BigQuery was sent the node rows:
      | node         | project    | online | netdata_ok | netdata_error | paging_ok | last_seen            |
      | photos       | schryer-eu | true   | true       |               | true      |                      |
      | schryer-home | schryer-eu | false  | false      | offline       | false     | 2026-12-08T11:01:00Z |
      | viewer-un65u | schryer-eu | true   | true       |               | true      |                      |
    And BigQuery was sent the check rows:
      | node         | tag        | kind  | name   | value | limit_value |
      | photos       | schryer-eu | disk  | /      | 85.0  |             |
      | photos       | schryer-eu | disk  | /mnt   | 25.0  |             |
      | photos       | schryer-eu | stamp | backup | 120.0 | 2160.0      |
      | photos       | schryer-eu | http  | immich | 1.0   |             |
      | viewer-un65u | home-node  | disk  | /      | 50.0  |             |
    And Cloud Monitoring was sent heartbeats for
      | project       | sender       |
      | observability | node-probe   |
      | schryer_eu    | photos       |
      | schryer_eu    | viewer-un65u |

  Scenario: A raised alarm is a check row, and a failing HTTP check stops the node's beat
    Given "photos" Netdata answers with the hand-written "netdata-photos-immich-down" and the alarms "netdata-alarms-disk"
    And "viewer-un65u" Netdata answers with the hand-written "netdata-viewer" and no alarm
    When I run "python3 -m observability.nodes --once --timeout 1"
    Then it succeeds
    And it prints "failing checks	schryer-eu/photos	5 checks"
    And BigQuery was sent the check rows:
      | node         | kind  | name            | value | status   |
      | photos       | disk  | /               | 85.0  |          |
      | photos       | disk  | /mnt            | 25.0  |          |
      | photos       | stamp | backup          | 120.0 |          |
      | photos       | http  | immich          | 0.0   |          |
      | photos       | alarm | disk_space_usage | 91.2 | CRITICAL |
      | viewer-un65u | disk  | /               | 50.0  |          |
    And Cloud Monitoring was sent heartbeats for
      | project       | sender       |
      | observability | node-probe   |
      | schryer_eu    | viewer-un65u |

  Scenario: An online node whose Netdata doesn't answer is recorded unreadable, and doesn't beat
    Given "viewer-un65u" Netdata answers with the hand-written "netdata-viewer" and no alarm
    When I run "python3 -m observability.nodes --once --timeout 1"
    Then it succeeds
    And BigQuery was sent the node rows:
      | node         | online | netdata_ok | paging_ok |
      | photos       | true   | false      | false     |
      | schryer-home | false  | false      | false     |
      | viewer-un65u | true   | true       | true      |
    And Cloud Monitoring was sent heartbeats for
      | project       | sender       |
      | observability | node-probe   |
      | schryer_eu    | viewer-un65u |

  Scenario: Without the tailnet status nothing is recorded, and the run fails
    Given the tailnet status cannot be read
    When I run "python3 -m observability.nodes --once --timeout 1"
    Then the exit code is 1
    And stderr mentions "the tailnet status could not be read"
    And the "bigquery" service was asked nothing

  Scenario: Rows BigQuery refuses fail the run; healthy nodes still beat, the probe doesn't
    Given "photos" Netdata answers with the hand-written "netdata-photos" and no alarm
    And "viewer-un65u" Netdata answers with the hand-written "netdata-viewer" and no alarm
    And BigQuery refuses every node row as "invalid"
    When I run "python3 -m observability.nodes --once --timeout 1"
    Then the exit code is 1
    And stderr mentions "BigQuery refused 3 of 3 node_probes rows: invalid"
    And Cloud Monitoring was sent heartbeats for
      | project    | sender       |
      | schryer_eu | photos       |
      | schryer_eu | viewer-un65u |

  Scenario: When nothing is recorded and no node passed, nothing beats
    Given BigQuery refuses every node row as "invalid"
    When I run "python3 -m observability.nodes --once --timeout 1"
    Then the exit code is 1
    And the "monitoring" service was asked nothing

  Scenario Outline: A bad NODE_PROBE is refused before anything is read
    Given the environment sets "NODE_PROBE" to "<value>"
    When I run "python3 -m observability.nodes --once --timeout 1"
    Then the exit code is 2
    And stderr mentions "NODE_PROBE"
    And the "bigquery" service was asked nothing

    Examples:
      | value                                  |
      | not json                               |
      | {}                                     |
      | {"tags": {"tag:schryer-eu": "x"}}      |
      | {"tags": {"a": "b"}, "stamps": [{"name": "b"}]} |

  Scenario: Told to stop, it ends its pass and goes at once
    Given "photos" Netdata answers with the hand-written "netdata-photos" and no alarm
    And "viewer-un65u" Netdata answers with the hand-written "netdata-viewer" and no alarm
    When the node probe runs on, and is told to stop during its first pass
    Then it went within 5 seconds, its pass recorded
