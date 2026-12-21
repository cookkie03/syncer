# Syncer Google OAuth token layout

## Goal

Keep the active Google OAuth files together under `setup/google/`, while preserving separate, least-privilege grants for Google Calendar and Google Contacts. Each service continues to receive the token format and access it expects.

## Decision

Use two independently authorized tokens in one central directory:

- `setup/google/calendar-token.json` for vdirsyncer, scoped to Google Calendar.
- `setup/google/contacts-token.json` for the Contacts backup, scoped to Google Contacts.
- Keep the existing Desktop OAuth client file in `setup/google/client_secret.json` and the Calendar client marker beside the Calendar token.

The one-consent/two-compatibility-file alternative is not selected. It would make both services depend on a shared refresh grant while still requiring separate serialized files; keeping those copies reliably aligned adds complexity without removing the two service files.

## Components and data flow

1. `setup/pc_auth.sh` continues to prepare OAuth on a browser-capable computer.
2. `setup/google/authorize-desktop.py` requests the two active scopes separately and saves each token in `setup/google/`. Successful replacement preserves the previous file as a permission-restricted backup.
3. `setup/check-portable.py` validates both files, their required scopes, and their association with the configured Desktop client without printing token values.
4. Compose mounts the Calendar token read-write for vdirsyncer and the Contacts token read-only for `google-contacts-backup`. Each container receives only its own token file. The client JSON remains a separate read-only mount.
5. The project copy, including ignored local OAuth files, is transferred to the NAS by Luca. The affected containers are recreated there and verified through logs and a newly completed Contacts snapshot plus a successful Calendar sync.

## Migration and secret handling

- Add explicit ignore rules for the new token paths and their timestamped backups. No OAuth token or client secret may be tracked by Git.
- Preserve existing files under `vdirsyncer/token/` and `vdirsyncer/state/token/` during migration. Move active Calendar and Contacts files byte-for-byte to the new paths without overwriting an existing destination; keep older token backups in their ignored state location. The authorizer keeps a timestamped backup when replacing a token.
- Update any storage migration or setup checks that currently move active tokens into `vdirsyncer/state/token/` so they recognize the new canonical locations and do not move the files back.
- Keep any disabled Gmail token and its behavior outside this change.
- Do not print token contents, client secrets, or OAuth callback data in logs or command output.

## Compatibility and recovery

The service scopes remain isolated: revoking one grant must not revoke the other grant. Token refresh by vdirsyncer must continue to persist to the Calendar token file. Contacts must not be able to write the Calendar token or its own source file. The previous token contents remain recoverable at the canonical paths and through timestamped backups until both live services work.

If the current Desktop OAuth client is invalid, authorization must stop with a clear error and must not replace a previously working token. An authorization result without a refresh token must not be saved as a usable token.

## Acceptance criteria

- The authorizer creates or refreshes the two canonical files under `setup/google/`, each with only its required active scope.
- The portable check accepts valid files and reports missing, mismatched-client, or wrong-scope files without exposing credentials.
- Compose references the correct file for each service and uses read-write access only for vdirsyncer.
- Migration preserves old token files and refuses to overwrite canonical destinations.
- After Luca transfers the authorized project copy and recreates the two services, vdirsyncer completes a sync without OAuth errors and Google Contacts publishes a new complete snapshot.

## Out of scope

- Combining Calendar and Contacts scopes into one OAuth grant or one physical token.
- Changing backup behavior, Calendar pairings, Google client configuration, or the disabled Gmail/Notion integration.
- Running NAS deployment commands from this workspace.
