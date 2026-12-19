-- fact: fleet_runs
-- version: 1
-- reads: convergence.fleet_runs
--
-- What the convergence engine said of the fleet-wide runs a state repository's
-- fleet-runs.json asks it to start (nightly, security, ...), from the one table
-- convergence.fleet_runs (loaded from storage's fleet-runs buffer):
-- - kind `look`: every 30 minutes per declared run, and at once when its file's
--   commit changes, the run's next time (`slot`) and the commit it read;
-- - kind `start`: each change of a start's state (`dispatched`, `not-started`,
--   `skipped`, `lost`, `success`, ...), its `start_kind` (`time`, `skip`, `change`,
--   `person`), the time it is for and why. A start's newest fact is its state.
-- The engine writes what it saw, never that something is wrong. Its `by` column, a
-- person's email on a Run now, is not read here, so no signal or post can carry it.
SELECT
  'fleet_runs' AS fact,
  '1' AS fact_version,
  observed_at,
  kind,
  run,
  workflow,
  state_repository,
  state_commit,
  slot,
  late_after_minutes,
  start_kind,
  state,
  why,
  github_run
FROM convergence.fleet_runs
-- By when the engine said it: the table is partitioned on it.
WHERE observed_at >= {{since}}
