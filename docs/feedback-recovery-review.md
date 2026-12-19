# Offline feedback recovery review

Feedback stored under a release directory can disappear from the active service
when that directory is replaced. An older backup can contain records absent from
the current store while the current store contains newer records absent from the
backup. Restoring the old file over the current file would discard new feedback.

`scripts/review_feedback_recovery.py` compares two verified, self-contained SQLite
snapshots. Both inputs are opened with `mode=ro` and `query_only=ON`; missing files
are never created. WAL/journal sidecars are rejected: obtain a separately approved
SQLite online backup rather than copying an active main/WAL file. The tool makes
no network calls and never writes or merges a database.

```bash
python -m scripts.review_feedback_recovery \
  --baseline-snapshot /private/older-verified.sqlite3 \
  --current-snapshot /private/current-verified.sqlite3
```

Output contains fixed blocker codes, aggregate counts and hashes, never comments,
questions, answers, user identities, request/span IDs or source paths. It reports
baseline-only, current-only and identical/conflicting identity counts. Exact
schema drift, conflicting rows, submission-identity collisions, broken server
correlation, malformed payloads, active leases and incompatible pending FIFO
sequences block recovery review. Retry counters, backoff, delivery states and
correlation records are only read; no annotations are resent or cancelled.

A blocker-free report is not publication, restore or configuration authorization.
No combined candidate writer is included. A later separately reviewed recovery
must preserve every nonconflicting record from both snapshots, their full fields,
server-owned correlation, pending order and retry state. Never reconstruct the
store by submitting feedback again, and never reset an outbox to force delivery.

## Least-change operational plan

1. Retain the older verified backup and take a separately approved verified online
   snapshot of the current store. Preserve both with restrictive permissions.
2. Run the offline comparison and review exact schema/identity counts and blocker
   codes. A known old/new disjoint case requires union recovery, not replacement.
3. Review a candidate recovery procedure privately; require full-row, schema and
   correlation verification, exact retry/FIFO preservation and an exclusive new
   private destination. This tool does not create that candidate or authorize it.
4. Under separate approval, quiesce development feedback writers/dispatcher, take
   a final snapshot, repeat the review, and validate the final candidate before any
   path change. Keep both original stores and every verified backup.
5. A private path outside `/var/app/current`, such as
   `/var/lib/silverfund/feedback/feedback.sqlite3`, can protect same-instance
   deployments after an approved path/ownership/configuration change. It still
   resides on the instance root volume and does not establish instance-loss
   durability or support multiple divergent application instances.
6. A managed persistent volume with recovery controls or a durable shared feedback
   backend requires a separate resource/design approval. Do not repurpose the
   shared research PostgreSQL database or put SQLite WAL on a network filesystem
   as an unreviewed shortcut. Prove durability with an approved restore/replacement
   exercise before claiming records survive instance loss.

Comment-export configuration is independent of storage durability. When the
operator explicitly enables `CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED`, the
existing exporter includes bounded redacted comment text in hosted context
annotations. Disabling it excludes comments from later sends; it does not remove
comments already accepted by the provider. This review changes neither setting
nor existing hosted records.
