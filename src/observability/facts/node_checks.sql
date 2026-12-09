-- fact: node_checks
-- version: 1
-- reads: observability.node_checks
--
-- One row per check per watched node per pass of the node-probe, from the node's
-- Netdata: disk (percent used, per mount), stamp (a stamp file's age in minutes, and
-- the most it may age), http (1 when a local HTTP check answered as expected, else 0)
-- and alarm (a Netdata alarm raised WARNING or CRITICAL). A node whose Netdata wasn't
-- read that pass has no rows in it.
SELECT
  'node_checks' AS fact,
  '1' AS fact_version,
  probed_at,
  pass,
  node,
  tag,
  project,
  kind,
  name,
  value,
  limit_value,
  status
FROM observability.node_checks
WHERE probed_at >= {{since}}
