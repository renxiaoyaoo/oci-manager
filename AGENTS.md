# Project guide

This is a single-service Python application for comparing a default OCI account
with other OCI profiles and applying explicitly selected, supported differences.

## Commands

- Tests: `python -m unittest discover -s tests -v`
- Syntax check: `python -m compileall -q app tests`
- Compose validation: `docker compose config`
- Build and run: `docker compose up -d --build`
- Health check: `curl -fsS http://127.0.0.1:${APP_PORT:-8787}/health`

## Constraints

- Never commit OCI config files, private keys, API tokens, or the SQLite database.
- Managed OCI credentials are stored with restrictive permissions. Credential
  export is available only through authenticated, non-cacheable download APIs.
- A sync adapter must verify the resulting remote state before reporting success.
- Unsupported or ambiguous OCI resources remain read-only.

## Completion

Run the tests, syntax check, Compose validation, container health check, and a
focused authenticated API smoke test. UI changes also require a browser runtime
check when browser tooling is available.
