from __future__ import annotations

import uuid
from typing import Any

from . import oci_service
from .database import json_dump, json_load, now_iso, read_connection, row_dict, transaction


class AppError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _uuid() -> str:
    return str(uuid.uuid4())


def _public_account(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "profile_name": row["profile_name"],
        "display_name": row["display_name"],
        "is_default": bool(row["is_default"]),
        "enabled": bool(row["enabled"]),
        "home_region": row["home_region"],
        "regions": json_load(row["regions_json"], []),
        "status": row["status"],
        "last_error": row["last_error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_accounts() -> list[dict[str, Any]]:
    with read_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM accounts ORDER BY is_default DESC, display_name COLLATE NOCASE"
        ).fetchall()
    return [_public_account(dict(row)) for row in rows]


def get_account(account_id: str, include_private: bool = False) -> dict[str, Any]:
    with read_connection() as connection:
        row = connection.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise AppError("ACCOUNT_NOT_FOUND", "Account was not found.", 404)
    value = dict(row)
    return value if include_private else _public_account(value)


def import_account(profile_name: str, display_name: str | None) -> dict[str, Any]:
    try:
        result = oci_service.connection_test(profile_name)
    except oci_service.OciOperationError as exc:
        raise AppError(exc.code, str(exc), 422) from exc
    timestamp = now_iso()
    account_id = _uuid()
    with transaction() as connection:
        existing = connection.execute(
            "SELECT id FROM accounts WHERE profile_name = ?", (profile_name,)
        ).fetchone()
        if existing:
            raise AppError("PROFILE_EXISTS", "This OCI profile has already been imported.", 409)
        count = connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        connection.execute(
            """
            INSERT INTO accounts (
                id, profile_name, display_name, is_default, tenancy_id, home_region,
                status, regions_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
            """,
            (
                account_id,
                profile_name,
                display_name or result.get("tenancy_name") or profile_name,
                1 if count == 0 else 0,
                result["tenancy_id"],
                result["home_region"],
                json_dump(result["regions"]),
                timestamp,
                timestamp,
            ),
        )
    return get_account(account_id)


def import_account_credentials(
    profile_name: str,
    display_name: str | None,
    config_text: str,
    private_key_pem: str,
) -> dict[str, Any]:
    receipt = None
    try:
        receipt = oci_service.save_managed_profile(profile_name, config_text, private_key_pem)
        return import_account(profile_name, display_name)
    except oci_service.OciOperationError as exc:
        if receipt is not None:
            oci_service.rollback_managed_profile(receipt)
        status = 409 if exc.code == "OCI_PROFILE_EXISTS" else 422
        if exc.code == "OCI_STORAGE_UNAVAILABLE":
            status = 503
        raise AppError(exc.code, str(exc), status) from exc
    except Exception:
        if receipt is not None:
            oci_service.rollback_managed_profile(receipt)
        raise


def export_account_credentials(account_id: str) -> tuple[str, bytes]:
    account = get_account(account_id, include_private=True)
    try:
        bundle = oci_service.export_profile_bundle(account["profile_name"])
    except oci_service.OciOperationError as exc:
        raise AppError(exc.code, str(exc), 422) from exc
    return account["profile_name"], bundle


def export_all_account_credentials() -> bytes:
    profile_names = [account["profile_name"] for account in list_accounts()]
    if not profile_names:
        raise AppError("ACCOUNT_REQUIRED", "请先添加 OCI 账户。", 409)
    try:
        return oci_service.export_profiles_bundle(profile_names)
    except oci_service.OciOperationError as exc:
        raise AppError(exc.code, str(exc), 422) from exc


def update_account(
    account_id: str,
    display_name: str | None,
    enabled: bool | None,
    is_default: bool | None,
) -> dict[str, Any]:
    get_account(account_id)
    with transaction() as connection:
        if is_default is True:
            connection.execute("UPDATE accounts SET is_default = 0 WHERE is_default = 1")
        fields: list[str] = []
        values: list[Any] = []
        if display_name is not None:
            fields.append("display_name = ?")
            values.append(display_name)
        if enabled is not None:
            fields.append("enabled = ?")
            values.append(1 if enabled else 0)
        if is_default is not None:
            if is_default is False:
                current = connection.execute(
                    "SELECT is_default FROM accounts WHERE id = ?", (account_id,)
                ).fetchone()
                if current and current[0]:
                    raise AppError("DEFAULT_REQUIRED", "Choose another default account first.", 409)
            fields.append("is_default = ?")
            values.append(1 if is_default else 0)
        if fields:
            fields.append("updated_at = ?")
            values.append(now_iso())
            values.append(account_id)
            connection.execute(f"UPDATE accounts SET {', '.join(fields)} WHERE id = ?", values)
    return get_account(account_id)


def delete_account(account_id: str) -> None:
    account = get_account(account_id, include_private=True)
    if account["is_default"]:
        raise AppError("DEFAULT_REQUIRED", "Choose another default account before removal.", 409)
    with transaction() as connection:
        connection.execute("DELETE FROM accounts WHERE id = ?", (account_id,))


def connection_test(account_id: str) -> dict[str, Any]:
    account = get_account(account_id, include_private=True)
    try:
        result = oci_service.connection_test(account["profile_name"])
        with transaction() as connection:
            connection.execute(
                """
                UPDATE accounts
                SET status='active', last_error=NULL, home_region=?, regions_json=?, updated_at=?
                WHERE id=?
                """,
                (result["home_region"], json_dump(result["regions"]), now_iso(), account_id),
            )
        return {"status": "ok", "home_region": result["home_region"], "regions": result["regions"]}
    except oci_service.OciOperationError as exc:
        with transaction() as connection:
            connection.execute(
                "UPDATE accounts SET status='auth_failed', last_error=?, updated_at=? WHERE id=?",
                (exc.code, now_iso(), account_id),
            )
        raise AppError(exc.code, str(exc), 422) from exc
