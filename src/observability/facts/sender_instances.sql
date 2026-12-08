-- fact: sender_instances
-- version: 1
-- reads: status
--
-- One row per instance that reported: the pod or Cloud Run revision, as its
-- report names it (`sender`), with the sender it is (its prefix, the name
-- without its generated suffix, as sender_windows names it), the deployment
-- it belongs to (its generation, below), and when it first and last reported
-- from {{since}} on. The signal integrity rules read it: which senders write
-- the call log, and which of them come from more than one deployment.
--
-- A generation is what the name says of where an instance runs:
-- - a Deployment's pod (app-7d9f8c6b5d-x2k4p): its ReplicaSet, the name
--   without the pod's own suffix (app-7d9f8c6b5d), shared by its replicas;
-- - a Cloud Run revision (plan-00012-abc): the revision;
-- - a StatefulSet's pod (ingest-0): the set, its prefix, whatever ordinal;
-- - any other name: itself.
-- Two Deployments of one name in two namespaces have two ReplicaSets, so two
-- generations, as long as their pod templates differ; a rollout has two only
-- while the new one replaces the old. The call log records no namespace.
WITH reports AS (
  SELECT
    `at`,
    kind,
    sender,
    version,
    REGEXP_EXTRACT(
      sender,
      r'^(.+?)(?:-[0-9]{5}-[a-z0-9]{3}|-[bcdfghjklmnpqrstvwxz2456789]{6,10}-[bcdfghjklmnpqrstvwxz2456789]{5}|-[bcdfghjklmnpqrstvwxz2456789]{5}|-[0-9]+)?$'
    ) AS sender_prefix
  FROM {{dataset}}.status
  WHERE `at` >= {{since}}
)
SELECT
  'sender_instances' AS fact,
  '1' AS fact_version,
  '{{project}}' AS project,
  kind,
  sender_prefix,
  sender AS instance,
  CASE
    WHEN REGEXP_CONTAINS(sender, r'-[0-9]{5}-[a-z0-9]{3}$') THEN sender
    WHEN REGEXP_CONTAINS(sender, r'-[bcdfghjklmnpqrstvwxz2456789]{6,10}-[bcdfghjklmnpqrstvwxz2456789]{5}$')
      THEN REGEXP_EXTRACT(sender, r'^(.+)-[bcdfghjklmnpqrstvwxz2456789]{5}$')
    WHEN REGEXP_CONTAINS(sender, r'-[0-9]+$') THEN sender_prefix
    ELSE sender
  END AS generation,
  MIN(`at`) AS first_at,
  MAX(`at`) AS last_at,
  COUNT(*) AS reports,
  STRING_AGG(DISTINCT version, ',' ORDER BY version) AS versions
FROM reports
GROUP BY kind, sender_prefix, sender
