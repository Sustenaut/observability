-- fact: doc_link_checks
-- version: 1
-- reads: platform.doc_link_checks
--
-- One row per doc per checker per night, as a content repository's nightly link check
-- found it (pubrules' job-doc-links, pubdoc review --only links --json): passes as well
-- as failures, and `unchecked` when its links could not be tried, with no home node
-- attached or the node unavailable (its notes say which). `advisory` says the run let it
-- block nothing; the status is the checker's own verdict. The nightly writes what it
-- found, never that something is wrong; the integrations ingest pod loads its buffer
-- (storage's doc-link-checks tenant) into this table, which is only ever appended to.
-- A row is named by its repository, doc and checker, which stay the same night to night.
SELECT
  'doc_link_checks' AS fact,
  '1' AS fact_version,
  observed_at,
  repository,
  doc,
  checker,
  version,
  status,
  advisory,
  findings,
  notes,
  pubdoc,
  run_url
FROM platform.doc_link_checks
-- By when each doc was checked: the table is partitioned on it.
WHERE observed_at >= {{since}}
