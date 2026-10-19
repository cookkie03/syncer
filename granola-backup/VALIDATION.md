# Granola backup validation — 2026-10-19

> **PAUSED / NOT FUNCTIONAL as a complete automatic backup.** Historical tests
> below are retained as evidence; they do not establish readiness for deployment.
> See [module status](STATUS.md).

Branch: `codex/granola-backup`, based on `58d17a9`.

## Real Free-account export

The official export notification was received on 2026-10-19. Its download
required the user's existing Granola browser session, which downloaded a ZIP
containing one CSV. No API key or paid-plan endpoint was used. Signed links and
meeting content are excluded from Git, logs and this report.

Observed CSV columns: `document_id`, `user_email`, `document_title`,
`workspace_name`, `document_created`, `summary`, `notes`, `transcript`.
The importer now recognizes `notes` as personal notes and `document_created`
as the creation date, and accepts the original ZIP without manual extraction.

Validated against the real export:

- 3 exported notes, 3 summaries and 3 nonempty transcripts.
- 2 nonempty personal notes; the remaining empty cell is retained as empty.
- 114,424 transcript characters, 3,098 personal-note characters and 14,416
  summary characters were preserved with exact field equality.
- The original ZIP and CSV were retained byte for byte.
- Every original CSV column was compared with `note.json`; the summary,
  personal notes and transcript were checked in the rendered Markdown too.
- The local runner and the actual Docker entrypoint both published and verified
  the real snapshot: 3 notes, zero warnings. Health checks passed locally.

This establishes preservation of every exported row and field. It does not
establish that Granola exported notes excluded by its own rules (for example,
notes without a summary, deleted notes, or notes owned by someone else).

The tested script also published the persistent real-data snapshot in
`granola-backup/backup/current` on the mounted repository. The independent
`--verify` readback and `--health` commands both exited successfully there.
The original ZIP remains in the ignored `granola-backup/imports/` directory.
The one-time email monitor was paused after successful retrieval and verification.

## Automated verification

Python 3.12 with an isolated temporary virtual environment:

- 41 Granola tests, including the official ZIP/CSV schema, ZIP size limits,
  ambiguous multiple CSVs, invalid archives and protection against extracting
  ZIP member paths. All prior CSV and API contract tests remain covered.
- The actual entrypoint, CLI, watcher, failure recovery, health and SHA-256/count
  verifier are exercised. A test runs the Free importer from the exact file
  payload declared by the Dockerfile plus the mounted storage helper.
- Synthetic API tests use only loopback HTTP and fake credentials, covering
  pagination, large transcripts, retry/backoff, access denial, budgets, redaction
  and preserving the previous snapshot on incomplete retrieval.
- All 7 existing shared snapshot-storage tests passed in the initial validation;
  the shared module has not changed.
- Compose configuration parsed for default services, Granola alone and Granola
  plus Notion. Optional profile, read-only imports, memory cap and health command
  were inspected. Python compilation and shell syntax checks passed.

## Runtime boundary

The local Docker daemon is unavailable (`/var/run/docker.sock` absent). No image
build/container execution or NAS Docker deployment is claimed. No NAS SSH
commands were run. Only the new Granola module's imports and backup directory are
used for its persistent real-data snapshot; other services' production data is
untouched. NAS container image, mounts and network still require deployment-time
verification.
