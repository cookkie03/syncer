# Automatic Granola backup through MCP — live feasibility test

> **PAUSED / NOT FUNCTIONAL as a complete automatic backup.** Historical tests
> below are retained as evidence; they do not establish readiness for deployment.
> See [module status](STATUS.md).

Test date: 2026-10-19. Existing branch: `codex/granola-backup`.

## Result

The connected Free account cannot produce a complete automatic backup through
MCP. The live server, not only the documentation, denied transcript access and
restricted history to the last 30 days. A client running in Docker would inherit
these same service-side restrictions.

## Tests against the connected account

- `get_account_info`: effective `mcp_plan` is `free`; personal-note scope.
- `list_meetings`: requested all history, from 2000-01-01 to 2026-10-19.
  The response explicitly clamped the range to the last 30 days and returned
  one note. The verified official export contains three notes; the other two
  were created more than 30 days earlier. No attempt was made to bypass the
  history limit through another tool or by addressing older note IDs.
- `get_meetings` for the accessible recent note: personal notes and AI summary
  were returned. After decoding XML transport entities and trimming surrounding
  whitespace, both match their
  corresponding CSV fields exactly: 255 and 6,405 characters respectively.
- `get_meeting_transcript` for that accessible recent note: denied with the
  explicit error `Transcripts are only available to paid Granola tiers.`
  The server says not to retry unless the plan changes. No alternate tool was
  used to try to recover the denied transcript.

No private note content, note identifiers, account identifiers, signed links,
or OAuth credentials are included in this document or Git.

## What was verified about containerization

Unauthenticated protocol discovery was tested separately from account access:

- `POST https://mcp.granola.ai/mcp` with a valid MCP initialize envelope returned
  HTTP 401, as expected without authorization.
- Protected-resource metadata discovery returned HTTP 200 and identifies
  `https://mcp-auth.granola.ai` as the authorization server and `mcp` as the
  resource scope. Bearer authorization headers are supported.
- Authorization-server metadata discovery returned HTTP 200. It advertises
  authorization-code and refresh-token grants, PKCE S256 and a registration
  endpoint. Device-code authorization and its endpoint are also advertised,
  allowing an initial interactive authorization from another device in principle.
  Offline access is advertised among the authorization scopes.

This verifies protocol and advertised capabilities, not a working standalone
OAuth session. Tokens belonging to Codex's connector were not extracted or
copied. A dedicated client would need its own initial authorization and an
actual refresh/restart test before claiming unattended operation.

## Concrete architecture if transcript access is enabled

A separate MCP client can use Streamable HTTP without an LLM in the container:

1. Authorize the dedicated backup client once on the PC using the server's
   advertised OAuth flow; securely persist its refresh credentials in an ignored
   state directory mounted into the container. No browser is needed during
   ordinary scheduled runs after authorization, subject to successful renewal.
2. Initialize the MCP session and check effective plan and access capabilities.
   Fail before publishing if full transcripts are unavailable.
3. Enumerate all accessible notes, following explicit truncation/pagination
   indicators. Do not treat a plan-limited history window as account-wide
   inventory or interpret notes falling outside that window as deleted.
4. Fetch note details in supported batches, retaining raw structured responses,
   personal notes, summaries, attendees and available attachment metadata.
5. Retrieve transcripts using successive `offset=next_offset` calls until
   `truncated=false`. Require forward progress and exact completion rather than
   publishing only the first 40,000/80,000 characters.
6. Normalize the collected data into the existing snapshot writer. Keep the
   existing locking, request budgets, staging verification, hashes, retention
   and health checks. Test token renewal, container restarts, scope changes,
   partial reads and publication failures before deployment.

A Free-only client could automate recent personal notes and summaries. It could
retain old transcripts from the existing ZIP archive, but it could not download
transcripts for new meetings. Such a system would not satisfy the requested
minimum fields and must not report itself as a complete automatic backup.

Consequently no partial MCP backend was installed as the default, and the
verified ZIP archive was preserved. Full automatic MCP backup remains blocked
by the connected account's transcript permission; containerization does not
remove that restriction.

Official reference: https://docs.granola.ai/help-center/sharing/integrations/mcp
