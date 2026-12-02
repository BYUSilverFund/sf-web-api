# Chatbot development deployment preparation

The API retains financial tools and optional observability already on dev, adding
company-aware and multi-section research retrieval, same-fund conversation context,
native PDF/PPTX/XLSX/XLSM/DOCX citation metadata, authenticated original downloads,
and durable opt-in feedback with optional hosted annotation delivery.
No ingestion or frontend repository changes are included in this API branch.

## Existing schema compatibility

The API can deploy before migration 004. Retrieval detects whether both native
metadata columns exist, retains the legacy PDF SQL when they are absent, and
retains legacy retrieval after an additive migration when a scope has no native
records. Fund predicates use optional JSON projections and exclude unknown or
unassigned ownership even in All Funds. Schema files are never applied at startup
or by the deployment workflow.

The original-download route resolves a trusted indexed document record under
existing Cognito authentication. It checks fund ownership, source identity, the
fixed private bucket/key and an ETag/optional VersionId before streaming. Existing
records without verified native source identity return unavailable; deploying the
route does not make legacy Quant originals or unpublished documents downloadable.
The selected fund narrows results; it does not grant privileges or require groups.

Migration 003 is retained as existing schema history, already applied to the
intended database according to prior review. Migration 004 remains a separate
manual action before native Office publication; see the transactional procedure
in [migrations/README.md](../migrations/README.md). This branch applies neither.

## Deployment workflow and review

The existing deploy workflow runs on pushes to dev or prod. A feature-branch push
does not deploy, and the workflow has no manual or pull-request deployment trigger.
The separate CI workflow tests pull requests targeting dev/prod. Merging the
reviewed PR into dev creates the push that starts development deployment.

Direct pushes to dev also match the existing trigger. The dev branch was reported
unprotected during preparation; requiring PRs must be enforced separately through
repository settings. This branch does not change branch protection, production
infrastructure, or the production packaging path.

Development packaging uses scripts/package_deployment.py to include only app
Python sources, Procfile and requirements.txt, with a byte manifest. It excludes
tests, migrations, dotenv, SQLite stores, research documents and local caches.
The current runtime dependencies are already present on the development base;
none need to be added for these changes. Development uses Python 3.14; CI uses 3.13.

## Validation

- Full API suite on Python 3.13 and 3.14: 513 passed, 15 skipped on each.
  Skips require opt-in database or private research fixtures.
- Ruff lint and format checks passed.
- Twelve generated legacy retrieval queries, covering all fund selections and
  ordinary/target-price questions, executed against pre-004 column projections in
  a read-only disposable PostgreSQL session. The stored row fingerprint stayed
  unchanged. This is compatibility testing, not a fresh shared-RDS audit.
- Existing read-only PostgreSQL fund-filter tests: five passed separately.
- Runtime ZIP integrity, extracted application import, health and unauthenticated
  document/feedback rejection were checked on both Python versions.
- Pinned runtime wheels resolve for Python 3.14 Linux ARM64, matching development.
- Python 3.14 emits existing pytest-asyncio deprecation warnings; all tests pass.

## Remaining actions after review

1. Merge into dev only after reviewing CI and the deployment target variables.
   Recheck current development health and maintenance-window stability; liveness
   alone does not establish chatbot readiness.
2. Leave local research mode unset on AWS. Verify live Cognito chat, financial
   tools, fund isolation and existing Quant citations after deployment.
3. Before a separately authorized import, recheck the shared dev/prod database
   impact and source revisions, review/apply 004 transactionally, and use the
   existing ingestion publisher with cached embeddings and the approved target.
   No document import or source upload is part of this branch.
4. Verify native citations and authenticated S3 downloads end to end after
   publication. S3 access must come from the existing runtime role; no browser
   credentials, public bucket or CORS change is introduced.
5. Configure feedback storage on persistent local storage if feedback is to be
   enabled; it otherwise returns a controlled unavailable response. Existing
   SQLite support is preserved and is not shared multi-instance storage.
   Enable telemetry/hosted delivery only with reviewed destination configuration.
   Credentials remain outside Git and outside the bundle.

No AWS deployment, database migration, application database write, or S3 upload
was performed to prepare this branch. Tests use mocks/temporary local feedback
fixtures; the PostgreSQL checks are read-only.
