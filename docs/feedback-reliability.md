# Development feedback reliability — December 8, 2026

This change is prepared for review only. It makes no AWS configuration change,
RDS/S3 write, deployment, manual annotation resend or live feedback mutation.

## Evidence and current state

Development EB `dev-sf-web-api-env` is Green, version `2026-12-08-171351`, on
instance `i-01ca6818636384bf0`. Its configured SQLite file is
`/var/app/current/chatbot_feedback.sqlite3`, on the instance's XFS root volume.
The fresh snapshot contains **5 feedback rows, 5 outbox rows and 8 trace links**;
outbox state is **4 pending (`http_422`) and 1 cancelled**. This supersedes the
older three-record count. Preserve cancelled records as well as pending records.

A read-only SSM inspection opened the live database with `mode=ro` and
`query_only=ON`, pinned a read transaction, and used SQLite's online backup API to
an **in-memory destination**. `integrity_check` returned `ok`. All tables' complete
row sets, including rowids, and sqlite_master schema matched the same source
snapshot. The destination was discarded on close: **this was verification, not
a persisted recovery backup**. No private content or credentials were printed.
The current store uses journal mode `delete` and had no WAL/SHM sidecars. No live
journal setting or checkpoint operation was issued.

## Backup utility and WAL handling

`scripts/backup_chatbot_feedback.py` uses SQLite's online backup API rather than
copying a live `.sqlite3` file. SQLite includes committed data visible through WAL
in the consistent source snapshot. Do not use `immutable=1`, copy only the main
file, or separately copy main/WAL files while writers continue.

The utility:

- Opens an existing source read-only and pins one transaction for schema/data
  verification. Never creates a missing source or invokes the exporter.
- Creates a new destination exclusively, mode 0600, in an existing private
  directory; refuses overwrite, same-source and public-directory destinations.
- Preserves every original table field, payload, reporter key, target, attempt,
  next-attempt time, lease, delivered status, error and rowid. Outbox rowid matters
  for per-span FIFO. No retry counters or timestamps are reset.
- Closes/reopens the artifact read-only, checks integrity, compares schema and
  complete per-table snapshot hashes, and fsyncs file/directory. Output contains
  only integrity/schema status, table counts and hashes, never feedback content.
- Removes a failed new artifact. It cannot recover feedback removed by a previous
  deployment. Protect the private backup as sensitive data.

A pinned read transaction can briefly delay writers in DELETE journaling mode.
Schedule final migration with dev traffic/dispatcher quiesced. The source may
continue receiving feedback after an online snapshot; use a fresh final snapshot
after quiescing so those later submissions are not lost.

The local integration test maintains a WAL writer connection, disables automatic
checkpointing, writes committed feedback/links/retry leases, then verifies the
independently reopened backup contains those rows and FIFO IDs. It also verifies
source contents are unchanged and later source writes do not alter the backup.
No existing application/research database is used by these tests.

## Approved migration procedure (not executed)

1. Before any further application deployment, explicitly authorize a private
   backup destination and access/retention policy. An instance-local example is
   `/var/lib/silverfund/feedback-backups/`; create it with restrictive ownership
   and mode 0700. Directory creation and execution against live storage require
   separate approval. Keep copies on separately approved durable encrypted storage
   before any instance replacement; this PR does not configure that storage.
2. With approval, securely install the reviewed standalone, standard-library-only
   utility under `/var/lib/silverfund/tools/` first, **without deploying/replacing
   the application**. Run it with the instance Python runtime, for example:

   ```text
   python3 /var/lib/silverfund/tools/backup_chatbot_feedback.py
     --source /var/app/current/chatbot_feedback.sqlite3
     --destination /var/lib/silverfund/feedback-backups/feedback-<timestamp>.sqlite3
   ```

   Arguments are on one command line. Inspect integrity/count/hash output; retain
   the report privately. Verify ownership/readability as the API service account.
3. Obtain authorization to quiesce **development** feedback/chat submissions and
   its dispatcher. Take and verify a final snapshot after workers/writers stop.
   Retain the original store and snapshots. Never merge arbitrary SQLite files or
   replay submissions to reconstruct the outbox.
4. A safe path outside the release directory for same-instance deployments is
   `/var/lib/silverfund/feedback/feedback.sqlite3`. Provision its private parent and
   correct API service ownership, create the final verified copy there, and set
   `CHATBOT_FEEDBACK_DB_PATH` only in dev after approval. Check dotenv precedence,
   deployed artifact contents and actual process environment. This code does not
   create that directory, change environment variables or migrate automatically.
5. Restore the whole database, not selected tables. Verify full table hashes,
   rowids, schema, feedback ownership, outbox target, attempts, leases and next
   retry times. Restart only the dev API after approval and confirm its actual
   path. Normal expired-lease handling/backoff recovers workers; do not reset it.
6. Prevent multiple instances from getting divergent local stores. The suggested
   `/var/lib` path protects against release-directory replacement **only**, not
   root-volume/instance loss or load balancing across instances. Before treating
   feedback as durable, approve either a separately managed persistent encrypted
   volume with enforced single-writer attachment/recovery, or a purpose-built
   durable shared feedback/outbox backend. Do not put SQLite WAL on a network
   filesystem as a shortcut. No production or shared research-RDS changes here.

## Why the previous diagnostic was unavailable

PR #90 recognized structured `errors`/`detail` arrays. Arize documents an RFC 9457
Problem Details response with a free-text `detail` and a **top-level `error_code`**.
That shape was ignored by the parser. This mismatch is verified from code and
[Arize's error reference](https://arize.com/docs/ax/rest-reference/errors).
The actual discarded provider body was not recovered, so its exact code/field
cannot be asserted from the existing `http_422` logs.

The smallest diagnostic extension accepts only documented 422 machine codes:
`MISSING_REQUIRED_FIELD`, `INVALID_FIELD_VALUE`, `INVALID_ENUM_VALUE`. It may
identify a field from the documented `The '<field>' field...` prefix, only when
that field matches our strict annotation-schema path allowlist. All other prose
is discarded. An exact documented validation-problem URI can yield only the
fixed fallback code `unprocessable_entity`; unknown codes/URLs are suppressed.
Known reason with unknown field is reported at `body`, not as a guessed field.

Examples of safe output:

```text
validation=body.project_id:MISSING_REQUIRED_FIELD
validation=body.annotations[].values[].text:INVALID_FIELD_VALUE
validation=body:INVALID_ENUM_VALUE
```

Existing 8 KiB response bound, four-issue limit, code/path allowlists and status-only
outbox `last_error` remain. Raw bodies, detail/title/instance, arbitrary keys,
comments, research, inputs and secrets never enter logs. If the provider omits all
recognized machine fields and templates, diagnostics remain unavailable; obtaining
a provider-side specific reason is still required. Do not relax logging privacy.

## Payload and rejection status

Compared with current [v2 schema](https://api.arize.com/v2/spec.yaml): envelope
`project_id` + `granularity: SPAN` + `annotations`; record `record_id` is the
server-recorded span ID; `values` is a list of named label/score or text values.
`start_time` and `end_time` are optional and remain omitted (provider defaults).
Rating/flag names and enum labels match the earlier verified configurations.
No new mismatch was established. No payload fix is included without evidence.
Existing regression tests verify the selected project's exact span and trace
association, accepted 202 delivery, rejected 422 retention and automatic recovery.

## After code approval

Protect storage first using the separately authorized procedure above. Then
approve a dev-only deployment of this diagnostic patch. Let the **existing
automatic worker** retry when due; no new feedback or manual resend is needed.
Inspect `/var/log/web.stdout.log` for the allowlisted reason/field. If a specific
payload correction is established, review its smallest patch/regression test
before deploying it. A 422-class semantic mismatch is not cured by resetting
queues, project IDs or credentials without evidence.

Finally compare the same feedback IDs/outbox rows: `state=delivered`, non-null
`delivered_at`, unchanged payload/source association and ordinary attempt history.
Use a read-only Arize span query/UI to confirm `silverfund_rating`/`silverfund_flag`
and `silverfund_context` on the same project/span (allow ingestion lag). Cancelled
withdrawn ratings must remain cancelled. Preserve the verified snapshot for audit;
perform a separately approved restore/replacement exercise before declaring
storage durable. These acceptance steps have not been run against this patch.

## Validation results

Full API suite: **574 passed, 16 skipped** (explicit database/private-corpus and
sibling-checkout prerequisites unavailable in the isolated worktree). Hosted
telemetry and SQLite backup tests: **89 passed**, including four actual SQLite
integration tests and privacy/retry/span-correlation regressions. Ruff lint,
formatting and whitespace checks passed. No new dependencies. Existing successful
and failed export tests use synthetic fixtures/mocked transport, never AX writes.

SQLite backup/WAL guidance follows the [online backup API](https://www.sqlite.org/backup.html)
and [WAL documentation](https://www.sqlite.org/wal.html). No persistent live backup,
configuration migration, annotation retry or deployment was performed by this PR.

## Follow-up: actual minimal response observed

On December 8, a deliberately invalid **read-only** `POST /v2/spans` list query
used both `included_columns` and `excluded_columns`. That documented read query
was rejected with 422. Only response shape, sizes and allowlisted diagnostics were
inspected/output; no annotations, private spans or response bodies were logged.
The actual JSON contained `status`, `title` and a string `detail`, with no `type`,
`error_code` or structured list. This confirms that optional machine fields cannot
be required to recognize a provider validation response. It does **not** prove
that the annotation request has the same conflicting-fields error.

The parser now recognizes exact integer `status=422` plus the stable title
`Unprocessable Entity`. It preserves the existing explicit field-name extraction.
For unknown fields in otherwise recognized minimal problems, it emits only a
fixed semantic-validation code plus a bounded vocabulary of `hint_*` and
`field_mentioned` signals. These are **hints, not confirmed rejected fields**;
echoed provider inputs can contain the same words. No arbitrary prose or values
are interpolated into diagnostic output. Unknown titles/status formats still fail
closed, and all existing byte/issue limits and retry behavior remain unchanged.

The previous parser returned no diagnostics for that real read-only response.
The revised parser was verified against another read-only response and emitted
only `body:unprocessable_entity,body:hint_conflicting_fields`. No annotation
endpoint was called. No annotation payload correction is justified by this
read-only query's failure.

The current [SDK annotate implementation](https://arize-client-python.readthedocs.io/en/latest/_modules/arize/spans/client.html)
constructs the same `AnnotateSpansRequest` envelope our exporter sends. It accepts
span `record_id`, `SPAN` granularity, named label/score/text values and omitted
optional lookup timestamps. Simply removing score, changing IDs, changing
projects, or switching clients would be speculative without the annotation
endpoint's specific reason. Let the existing automatic retries provide the new
safe hints after a separately approved deployment. Protect the SQLite store first.

## AX categorical label-only payload

The December 8 development logs now report mentions of `label` and `score` in
Arize's rejection. A read-only configuration check confirms both
`silverfund_rating` and `silverfund_flag` are CATEGORICAL, with the expected
label-to-score mappings. This narrows the suspect annotation value but does not
recover the exact provider sentence or prove that all label-plus-score requests
are invalid.

The exporter now uses the supported minimal label-only input for those two AX
configs, for example:

```json
{"name": "silverfund_rating", "label": "thumbs_down"}
```

It no longer supplies a redundant numeric score on each categorical AX write.
`silverfund_context` remains a separate FREEFORM text value; project, granularity,
server-recorded span/trace association, privacy bounds and 202 acknowledgment
requirements are unchanged. Phoenix's separate numeric result remains unchanged.
No new SDK dependency or provider/configuration write is needed.

References: [Arize spans annotate](https://arize.com/docs/api-clients/python/version-8/client-resources/spans)
shows a label-only AnnotationInput example, and
[categorical configuration](https://arize.com/docs/api-clients/python/version-8/client-resources/annotation-configs)
defines discrete labels with optional numeric mappings. The generic documentation
also shows label-plus-score input. Therefore this is a targeted compatible payload
simplification supported by the logs, **not a claim that documentation universally
prohibits the old shape**. Live acceptance still requires ordinary automatic retry
validation after an approved deployment.

Existing outbox payloads store feedback kind, not a prebuilt provider annotation.
The serializer change therefore applies to pre-existing pending records without
rewriting snapshots, IDs, target identity, attempts, leases or backoff. Tests seed
pre-existing 422 rows and verify the next due attempt uses label-only AX values,
retains the original span/trace, and preserves snapshots. Do not reset the queue or
manually resend. Protect SQLite outside the deployment directory before merging
(dev merges automatically deploy). No live file/configuration changes are made
by this code change.
