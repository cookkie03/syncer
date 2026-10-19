# Granola module status

**Status: PAUSED / NOT FUNCTIONAL**

**Deployment readiness: NO**

**Decision date: 2026-10-19**

The user paused this module because it does not satisfy the required outcome:
an unattended, containerized backup including full transcripts, personal notes
and AI summaries.

## Evidence retained

- CSV/ZIP ingestion, snapshot publication and integrity verification work on the
  tested export, but obtaining the export requires a manual Granola request.
  This is a verified archive, not the requested automatic backup system.
- The connected Free MCP account returns personal notes and summaries only
  within its 30-day history window. Full transcript access was explicitly denied.
- The official API backend requires a paid plan and has not been validated
  against a live account. Standalone MCP OAuth renewal is also untested.
- No Docker container build/runtime or NAS Docker deployment has been validated.

See [archive validation](VALIDATION.md) and [live MCP findings](MCP-FEASIBILITY.md).

## Pause boundary

Do not deploy or enable the experimental `granola` Compose profile while paused.
It remains opt-in and excluded from normal Compose startup. No further
implementation, authorization or deployment is planned until the user explicitly
resumes this work and a viable source can meet every required field automatically.

Retain the code, tests, original downloaded exports and verified snapshots.
Their presence must not be reported as a functioning automatic backup service.
The one-time export email monitor was disabled after the export was retrieved.
