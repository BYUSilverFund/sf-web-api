# Chatbot schema history

- `001_chatbot_schema.sql`: earlier manifest/chunks design.
- `002_chatbot_ingestion_schema.sql`: current ingestion_state/embeddings baseline.
- `003_chatbot_fund_metadata.sql`: recovered metadata-only addition, retained for
  new database setup after 002. The original selector worktree called its combined
  baseline/metadata file `002_chatbot_fund_metadata.sql`; the active repository
  separates the metadata addition as 003 to avoid duplicate migration numbering.

**Do not execute either baseline or metadata migration against the intended
existing database for this recovery.** Its metadata schema and exact 109-row Quant
manual backfill were already applied on November 9, 2026. No migration ledger is
being rewritten and no migration is automatically applied by this change.

Original immutable review/application evidence remains in
`../../.fund-selector/sf-web-api/migrations/quant-fund-review/`, including
`application-report.md`, `apply-result.json`, `verification.json`, `dry-run.json`,
and the SQL reviewed at that time. Its historical proposed-only comments were
not rewritten. Restoring application code requires no database change.

## Native-format compatibility

`004_chatbot_native_metadata.sql` adds native JSON metadata and permits NULL physical
PDF pages for Office records. It was validated only in an isolated local pgvector
server. It is never applied automatically and has NOT been applied to shared RDS.
A separate target/migration/write authorization is required before an AWS import.

### Reviewed execution procedure for 004 (not executed here)

Use the existing 004 file; there is no migration generator or startup migration.
This procedure changes schema only and does not import documents.

1. Before a separately authorized execution, verify the exact account, region,
   RDS endpoint, database and TLS identity. Development and production currently
   share a database according to the saved preflight; obtain approval for that
   shared impact. Capture complete Quant rows/state (including vectors and
   timestamps), schema and a recoverable backup. Inspect 004's three statements
   and confirm the expected pre-migration schema.
2. In one manual psql session, enable ON_ERROR_STOP, then BEGIN,
   SET LOCAL lock_timeout='5s' and SET LOCAL statement_timeout='30s'.
   Lock chatbot.ingestion_state, chatbot.embeddings in
   SHARE ROW EXCLUSIVE MODE. Capture the rows/state again under the lock.
3. Execute the reviewed 004_chatbot_native_metadata.sql in that transaction.
   Confirm both metadata columns are JSONB, NOT NULL, default {},
   and embeddings.page is nullable. Compare every pre-existing row, vector,
   timestamp, key and fund assignment against the locked snapshot; the only row
   representation addition should be empty metadata where previously absent.
4. Issue COMMIT only after every comparison passes; otherwise ROLLBACK.
   A SQL error leaves the transaction aborted and requires rollback. Recheck
   schema and Quant after commit. Keep the additive columns on application
   rollback; do not drop them or delete sources as an automatic recovery action.

Deploy and verify the native reader before any separately approved Office import.
An import failure rolls back its transaction; retain the prior document generation
and exact target snapshot for any later, separately reviewed data recovery.
