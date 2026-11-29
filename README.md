# OCI Account Config Sync

A small self-hosted application that compares OCI account configuration against
one default account, highlights meaningful differences, applies explicitly
selected supported differences, and shows the latest known monthly total cost.

## Scope

- Import and test profiles from a read-only mounted OCI config directory.
- Select one account as the comparison baseline.
- Scan subscribed regions for authentication policy, Security Lists, NSGs, and
  compartment quotas when the profile is authorized to read them.
- Ignore account-specific identifiers and other non-semantic fields.
- Sync existing Security List rules after a fresh-state check and verify by
  rereading OCI. Other resource types remain read-only until a safe adapter is
  implemented.
- Read the latest known month-to-date total through OCI Usage API.

The app intentionally has no snapshots, backup, rollback, resource lifecycle
management, free-tier forecasting, or notification subsystem.

## Run on the Pi

1. Copy `.env.example` to `.env`.
2. Set `OCI_CONFIG_DIR` to the directory containing OCI `config` and its key
   files. The directory is mounted read-only at `/oci`.
3. Set `APP_API_TOKEN` to a long random value. The browser keeps it only in
   session storage.
4. Run `docker compose up -d --build`.
5. Open `http://<pi-address>:8787` when LAN binding is enabled, or use the
   configured reverse proxy.

The container uses host networking so it can reuse a Pi-local HTTP proxy for OCI
access. The default bind address is `127.0.0.1`. Set
`APP_BIND_ADDRESS=0.0.0.0` only when LAN access is intended and keep API
authentication enabled.

## OCI profile paths

Profiles may contain absolute `key_file` paths from the host. If that path does
not exist inside the container, the app safely retries `/oci/<basename>` so a
typical config and key file stored in the same mounted directory work without
editing the original OCI config.

## API

`GET /health` is public and contains no account data. All `/api/v1` endpoints
require `Authorization: Bearer <APP_API_TOKEN>`.

Important endpoints:

- `POST /api/v1/accounts/import`
- `PATCH /api/v1/accounts/{id}`
- `POST /api/v1/accounts/{id}/connection-test`
- `POST /api/v1/scans`
- `GET /api/v1/differences`
- `POST /api/v1/sync-previews`
- `POST /api/v1/sync-jobs`
- `GET /api/v1/costs/current`

## Development

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.lock
APP_API_TOKEN=development-token-please-change \
APP_DATABASE_PATH=/tmp/oci-config-sync.db \
python -m unittest discover -s tests -v
```
