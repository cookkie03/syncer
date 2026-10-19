# Granola backup validation — 2026-10-19

Branch: `codex/granola-backup`, based on `58d17a9`.

Completed locally with Python 3.12 in an isolated temporary virtual environment:

- 36 Granola tests passed. Synthetic CSV coverage includes Unicode, quotes,
  multiline fields, transcripts beyond 128 KiB, exact source retention, personal
  notes and summary readback, duplicate identities, malformed/truncated CSVs,
  explicit header mapping, source mutation, missing-meeting protection and updates.
- The actual entrypoint, CLI, watcher, failure recovery, health and SHA-256/count
  verifier passed. A test copies the exact files declared in the Dockerfile into
  a temporary application directory and runs the Free importer from that payload.
- Local HTTP contract tests covered pagination, transcripts beyond 80,000
  characters, complete final-page readback, rate limiting, server errors,
  denied access, repeated cursors, budgets, redaction and preserving the previous
  snapshot on incomplete retrieval. They used no real API key.
- All 7 existing shared snapshot-storage tests passed.
- Docker Compose configuration parsed for default services, Granola alone, and
  Granola plus Notion. Free defaults, optional profile, read-only imports mount,
  256 MiB memory cap, shared storage helper and health command were inspected.
- Python compilation and shell syntax checks passed.

The local Docker daemon is unavailable (`/var/run/docker.sock` absent), so no
image build/container or NAS deployment is claimed. No NAS SSH commands were run.
Other services' source code and production backup data were not modified.

Pending: the user's requested official Granola CSV, its actual header mapping,
real import/readback and personal-notes coverage. Granola documents Free exports
with summary and transcript history but does not explicitly guarantee a private
notes column. Synthetic tests do not establish that real exports contain every
requested field or every account note. The API backend requires a paid plan and
has not been tested against a live account.

The user requested email monitoring and automatic collection of the export.
A thread heartbeat checks for the Granola export every 10 minutes and continues
the real-data verification when it arrives. Export links may require browser
sign-in and expire after 24 hours. No signed download link belongs in Git or logs.
