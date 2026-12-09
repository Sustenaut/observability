-- fact: node_probes
-- version: 1
-- reads: observability.node_probes
--
-- One row per watched tailnet node per pass of observability's node-probe, five
-- minutes apart: whether the control plane had it online, whether its Netdata was
-- read, and whether it passed its paging checks (online, Netdata read, every HTTP
-- check answering), the passes in which the probe wrote its heartbeat as that node.
-- A node is <tag>/<node>: the watched tag it was read for and its tailnet short name.
SELECT
  'node_probes' AS fact,
  '1' AS fact_version,
  probed_at,
  pass,
  tailnet,
  node,
  tag,
  project,
  online,
  last_seen,
  netdata_ok,
  netdata_error,
  paging_ok
FROM observability.node_probes
-- By when each node was read: the table is partitioned on it.
WHERE probed_at >= {{since}}
