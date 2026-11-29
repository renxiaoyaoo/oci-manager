# OCI Manager

A small self-hosted application that compares OCI account configuration against
one default account, highlights meaningful differences, applies explicitly
selected supported differences, and shows the latest known monthly total cost.

## Scope

- Add and test OCI accounts by pasting the configuration preview and PEM key in the web UI.
- Select one account as the comparison baseline.
- Run OCI Terraform Provider Resource Discovery across the tenancy, every
  accessible compartment, and every subscribed region. The coverage report
  distinguishes complete, partial, unauthorized, timed-out, and unsupported
  scopes instead of treating unread configuration as unchanged.
- Keep dedicated readers for authentication policy, Security Lists, NSGs, and
  compartment quotas so the existing Security List sync path remains safe.
- Ignore account-specific identifiers and other non-semantic fields.
- Sync existing Security List rules after a fresh-state check and verify by
  rereading OCI. Other resource types remain read-only until a safe adapter is
  implemented.
- Read the latest known month-to-date total through OCI Usage API.

The app intentionally has no snapshots, backup, rollback, resource lifecycle
management, free-tier forecasting, or notification subsystem.

## What is an OCI Profile?

An OCI Profile is a named section in the OCI SDK/CLI `config` file. It contains
the user OCID, tenancy OCID, API key fingerprint, region, and path to the PEM
private key used to sign API requests. It is not an OCI Console password. The
authenticated web form stores it only in the private `OCI_CONFIG_DIR` mount;
it is not written to the database, application logs, or Git.

For each OCI account:

1. In OCI Console, open the user's settings, choose **API Keys**, add an API
   signing key, download the private key, and copy the generated configuration
   file preview. See Oracle's guides for [API signing
   keys](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/apisigningkey.htm)
   and the [SDK configuration
   file](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/sdkconfig.htm).
2. Open the web UI, choose **Add account**, then paste the Configuration File
   Preview and matching PEM private key. The app validates the credentials and
   stores them in `OCI_CONFIG_DIR` with mode `600`.
3. Give each account a unique Profile name. The pasted `key_file` path does not
   need editing because the app replaces it with its managed container path:

```ini
[DEFAULT]
user=ocid1.user.oc1..example
fingerprint=aa:bb:cc:dd
tenancy=ocid1.tenancy.oc1..example
region=ap-tokyo-1
key_file=/Users/example/.oci/oci_api_key.pem
```

The previous file-based workflow remains under **Import existing Profile** for
advanced compatibility. Private keys are never stored in the database, logs,
or API responses.

## Run on the Pi

1. Copy `.env.example` to `.env`.
2. Set `OCI_CONFIG_DIR` to the private directory used for managed OCI credentials.
   The directory is writable only so the authenticated UI can save profiles.
3. Choose an authentication mode. `token` requires a long `APP_API_TOKEN`;
   `cloudflare_access` trusts the authenticated identity header injected by
   Cloudflare Access and should only be used with a loopback-bound origin.
4. Run `docker compose up -d --build`.
5. Open `http://<pi-address>:8787` when LAN binding is enabled, or use the
   configured reverse proxy.

The container uses host networking so it can reuse a Pi-local HTTP proxy for OCI
access. The default bind address is `127.0.0.1`. Keep this loopback binding when
using Cloudflare Tunnel. Set `APP_BIND_ADDRESS=0.0.0.0` only when LAN access is
intended and keep token authentication enabled.

## OCI profile paths

Profiles may contain absolute `key_file` paths from the host. If that path does
not exist inside the container, the app safely retries `/oci/<basename>` so a
typical config and key file stored in the same mounted directory work without
editing the original OCI config.

## API

`GET /health` and `GET /api/v1/auth-mode` are public and contain no account data.
Other `/api/v1` endpoints require either `Authorization: Bearer
<APP_API_TOKEN>` or a Cloudflare Access authenticated-user header, depending on
`APP_AUTH_MODE`.

Important endpoints:

- `POST /api/v1/accounts/import`
- `POST /api/v1/accounts/from-credentials`
- `GET /api/v1/accounts/credentials/export`
- `GET /api/v1/accounts/{id}/credentials/export`
- `PATCH /api/v1/accounts/{id}`
- `POST /api/v1/accounts/{id}/connection-test`
- `POST /api/v1/scans`
- `GET /api/v1/scan-runs/{id}`
- `GET /api/v1/differences`
- `POST /api/v1/sync-previews`
- `POST /api/v1/sync-jobs`
- `GET /api/v1/costs/current`

## Development

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.lock
APP_API_TOKEN=development-token-please-change \
APP_DATABASE_PATH=/tmp/oci-manager.db \
python -m unittest discover -s tests -v
```
