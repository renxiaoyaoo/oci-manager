from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Any, Callable

from . import oci_service
from .database import json_dump, json_load, now_iso, read_connection, row_dict, transaction
from .diffing import compare_items


class AppError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


_scan_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="oci-full-scan")
_scan_runs: dict[str, dict[str, Any]] = {}
_scan_runs_lock = Lock()
_full_scan_cooldown_hours = max(
    0.0, float(os.environ.get("OCI_FULL_SCAN_COOLDOWN_HOURS", "12"))
)
_full_scan_cooldown = timedelta(hours=_full_scan_cooldown_hours)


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
        "last_scan_at": row["last_scan_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_accounts() -> list[dict[str, Any]]:
    with read_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM accounts ORDER BY is_default DESC, display_name COLLATE NOCASE"
        ).fetchall()
        costs = {
            row["account_id"]: dict(row)
            for row in connection.execute("SELECT * FROM account_costs").fetchall()
        }
        latest_scans = {
            row["account_id"]: dict(row)
            for row in connection.execute(
                """
                SELECT s.* FROM scans s
                WHERE s.id = (
                    SELECT id FROM scans newer
                    WHERE newer.account_id = s.account_id
                    ORDER BY newer.started_at DESC LIMIT 1
                )
                """
            ).fetchall()
        }
    result = []
    for row in rows:
        account = _public_account(dict(row))
        cost = costs.get(row["id"])
        if cost:
            cost.pop("account_id", None)
        account["cost"] = cost
        scan = latest_scans.get(row["id"])
        account["scan"] = (
            {
                "status": scan["status"],
                "started_at": scan["started_at"],
                "components": json_load(scan["component_status_json"], {}),
                "error": scan["error"],
            }
            if scan
            else None
        )
        result.append(account)
    return result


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


def _save_scan(account: dict[str, Any], items: list[dict[str, Any]], components: dict[str, Any]) -> str:
    scan_id = _uuid()
    started = now_iso()
    partial = any(value.get("status") not in {"ok"} for value in components.values())
    status = "partial" if partial else "succeeded"
    with transaction() as connection:
        connection.execute(
            """
            INSERT INTO scans(id, account_id, status, component_status_json, started_at, finished_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (scan_id, account["id"], status, json_dump(components), started, now_iso()),
        )
        for item in items:
            connection.execute(
                """
                INSERT INTO config_items(
                    id, scan_id, account_id, category, resource_type, resource_key,
                    normalized_json, source_ref_json, sync_supported
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _uuid(),
                    scan_id,
                    account["id"],
                    item["category"],
                    item["resource_type"],
                    item["resource_key"],
                    json_dump(item["normalized"]),
                    json_dump(item["source_ref"]),
                    1 if item.get("sync_supported") else 0,
                ),
            )
        connection.execute(
            "UPDATE accounts SET last_scan_at=?, status=?, updated_at=? WHERE id=?",
            (now_iso(), "degraded" if partial else "active", now_iso(), account["id"]),
        )
    return scan_id


def scan_accounts(
    account_ids: list[str] | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    accounts = [get_account(value, include_private=True) for value in account_ids] if account_ids else [
        get_account(account["id"], include_private=True)
        for account in list_accounts()
        if account["enabled"]
    ]
    results: list[dict[str, Any]] = []
    for account in accounts:
        try:
            items, components = oci_service.scan_profile(
                account["profile_name"], json_load(account["regions_json"], [account["home_region"]])
            )
            scan_id = _save_scan(account, items, components)
            scan_status = (
                "partial"
                if any(value.get("status") != "ok" for value in components.values())
                else "ok"
            )
            results.append(
                {"account_id": account["id"], "scan_id": scan_id, "status": scan_status}
            )
        except Exception as exc:
            error = exc.code if isinstance(exc, oci_service.OciOperationError) else "SCAN_FAILED"
            scan_id = _uuid()
            with transaction() as connection:
                connection.execute(
                    """
                    INSERT INTO scans(id, account_id, status, started_at, finished_at, error)
                    VALUES (?, ?, 'failed', ?, ?, ?)
                    """,
                    (scan_id, account["id"], now_iso(), now_iso(), error),
                )
                connection.execute(
                    "UPDATE accounts SET status='degraded', last_error=?, updated_at=? WHERE id=?",
                    (error, now_iso(), account["id"]),
                )
            results.append({"account_id": account["id"], "scan_id": scan_id, "status": "failed", "error": error})
        if progress:
            progress(dict(results[-1]))
    return results


def _execute_scan_run(run_id: str, account_ids: list[str] | None) -> None:
    with _scan_runs_lock:
        _scan_runs[run_id]["status"] = "running"
        _scan_runs[run_id]["started_at"] = now_iso()
    try:
        def record_progress(item: dict[str, Any]) -> None:
            with _scan_runs_lock:
                _scan_runs[run_id]["items"].append(item)

        items = scan_accounts(account_ids, progress=record_progress)
        status = "succeeded" if all(item["status"] == "ok" for item in items) else "partial"
        with _scan_runs_lock:
            _scan_runs[run_id].update(
                status=status,
                finished_at=now_iso(),
            )
    except Exception:
        with _scan_runs_lock:
            _scan_runs[run_id].update(
                status="failed",
                error="SCAN_FAILED",
                finished_at=now_iso(),
            )


def start_scan_run(account_ids: list[str] | None = None) -> dict[str, Any]:
    if _full_scan_cooldown:
        with read_connection() as connection:
            latest = connection.execute(
                "SELECT MAX(started_at) AS started_at FROM scans WHERE status != 'failed'"
            ).fetchone()["started_at"]
        if latest:
            elapsed = datetime.now(UTC) - datetime.fromisoformat(latest.replace("Z", "+00:00"))
            if elapsed < _full_scan_cooldown:
                retry_at = datetime.fromisoformat(latest.replace("Z", "+00:00")) + _full_scan_cooldown
                raise AppError(
                    "SCAN_COOLDOWN",
                    "Full scan is limited to once every "
                    f"{_full_scan_cooldown_hours:g} hours. "
                    f"Try again after {retry_at.isoformat()}.",
                    429,
                )
    with _scan_runs_lock:
        if any(value["status"] in {"queued", "running"} for value in _scan_runs.values()):
            raise AppError("SCAN_IN_PROGRESS", "A full scan is already running.", 409)
        run_id = _uuid()
        run = {
            "id": run_id,
            "status": "queued",
            "created_at": now_iso(),
            "started_at": None,
            "finished_at": None,
            "items": [],
            "error": None,
        }
        _scan_runs[run_id] = run
    _scan_executor.submit(_execute_scan_run, run_id, account_ids)
    return dict(run)


def get_scan_run(run_id: str) -> dict[str, Any]:
    with _scan_runs_lock:
        run = _scan_runs.get(run_id)
        if run is None:
            raise AppError("SCAN_RUN_NOT_FOUND", "Scan run was not found.", 404)
        return dict(run)


def get_scan(scan_id: str) -> dict[str, Any]:
    with read_connection() as connection:
        row = connection.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
    if row is None:
        raise AppError("SCAN_NOT_FOUND", "Scan was not found.", 404)
    value = dict(row)
    value["component_status"] = json_load(value.pop("component_status_json"), {})
    return value


def _latest_scan(connection: Any, account_id: str) -> dict[str, Any] | None:
    row = connection.execute(
        """
        SELECT * FROM scans
        WHERE account_id = ? AND status IN ('succeeded', 'partial')
        ORDER BY started_at DESC LIMIT 1
        """,
        (account_id,),
    ).fetchone()
    return dict(row) if row else None


def _scan_items(connection: Any, scan_id: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT * FROM config_items WHERE scan_id = ?", (scan_id,)
    ).fetchall()
    return [
        {
            **dict(row),
            "normalized": json_load(row["normalized_json"]),
            "source_ref": json_load(row["source_ref_json"]),
            "sync_supported": bool(row["sync_supported"]),
        }
        for row in rows
    ]


def differences(target_account_id: str | None = None) -> list[dict[str, Any]]:
    with read_connection() as connection:
        default = connection.execute("SELECT * FROM accounts WHERE is_default = 1").fetchone()
        if default is None:
            raise AppError("DEFAULT_REQUIRED", "Set a default account first.", 409)
        baseline_scan = _latest_scan(connection, default["id"])
        if baseline_scan is None:
            raise AppError("SCAN_REQUIRED", "Scan the default account first.", 409)
        if target_account_id:
            targets = connection.execute(
                "SELECT * FROM accounts WHERE id = ? AND is_default = 0", (target_account_id,)
            ).fetchall()
        else:
            targets = connection.execute(
                "SELECT * FROM accounts WHERE is_default = 0 AND enabled = 1 ORDER BY display_name"
            ).fetchall()
        baseline_items = _scan_items(connection, baseline_scan["id"])
        result: list[dict[str, Any]] = []
        for target in targets:
            target_scan = _latest_scan(connection, target["id"])
            if target_scan is None:
                continue
            target_items = _scan_items(connection, target_scan["id"])
            items = compare_items(
                baseline_scan["id"], target_scan["id"], target["id"], baseline_items, target_items
            )
            for item in items:
                item["target_display_name"] = target["display_name"]
            result.extend(items)
        return result


def create_preview(difference_ids: list[str]) -> dict[str, Any]:
    available = {item["id"]: item for item in differences()}
    missing = [value for value in difference_ids if value not in available]
    if missing:
        raise AppError("DIFFERENCE_STALE", "One or more selected differences are no longer current.", 409)
    selected = [available[value] for value in difference_ids]
    targets = {item["target_account_id"] for item in selected}
    if len(targets) != 1:
        raise AppError("ONE_TARGET_REQUIRED", "A sync job can target only one account.")
    unsupported = [item["id"] for item in selected if not item["sync_supported"]]
    if unsupported:
        raise AppError("SYNC_UNSUPPORTED", "One or more selected differences are read-only.", 422)
    preview_id = _uuid()
    created = datetime.now(UTC)
    with transaction() as connection:
        connection.execute(
            """
            INSERT INTO sync_previews(
                id, baseline_scan_id, target_scan_id, target_account_id,
                items_json, created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                preview_id,
                selected[0]["baseline_scan_id"],
                selected[0]["target_scan_id"],
                selected[0]["target_account_id"],
                json_dump(selected),
                created.isoformat().replace("+00:00", "Z"),
                (created + timedelta(minutes=15)).isoformat().replace("+00:00", "Z"),
            ),
        )
    return {"id": preview_id, "target_account_id": selected[0]["target_account_id"], "items": selected, "expires_at": (created + timedelta(minutes=15)).isoformat().replace("+00:00", "Z")}


def run_sync(preview_id: str) -> dict[str, Any]:
    with read_connection() as connection:
        row = connection.execute("SELECT * FROM sync_previews WHERE id = ?", (preview_id,)).fetchone()
    if row is None:
        raise AppError("PREVIEW_NOT_FOUND", "Sync preview was not found.", 404)
    preview = dict(row)
    expires_at = datetime.fromisoformat(preview["expires_at"].replace("Z", "+00:00"))
    if datetime.now(UTC) >= expires_at:
        raise AppError("PREVIEW_EXPIRED", "Sync preview has expired.", 409)
    account = get_account(preview["target_account_id"], include_private=True)
    items = json_load(preview["items_json"], [])
    job_id = _uuid()
    with transaction() as connection:
        connection.execute(
            "INSERT INTO sync_jobs(id, preview_id, target_account_id, status, created_at) VALUES (?, ?, ?, 'running', ?)",
            (job_id, preview_id, account["id"], now_iso()),
        )
    results: list[dict[str, Any]] = []
    any_failed = False
    for item in items:
        sync_item_id = _uuid()
        try:
            if item["resource_type"] != "security_list" or not item["target_source_ref"]:
                raise oci_service.OciOperationError("SYNC_UNSUPPORTED", "No writer is available.")
            response = oci_service.sync_security_list(
                account["profile_name"],
                item["target_source_ref"],
                item["target_value"],
                item["baseline_value"],
            )
            status, code, message = "succeeded", None, "Verified against OCI."
            verified_at = now_iso()
            result = {"difference_id": item["id"], "status": status, **response}
        except oci_service.OciOperationError as exc:
            any_failed = True
            status, code, message, verified_at = "failed", exc.code, str(exc), None
            result = {"difference_id": item["id"], "status": status, "error": code, "message": message}
        with transaction() as connection:
            connection.execute(
                """
                INSERT INTO sync_items(
                    id, sync_job_id, difference_id, resource_key, status,
                    error_code, message, verified_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sync_item_id, job_id, item["id"], item["resource_key"], status, code, message, verified_at),
            )
        results.append(result)
    final_status = "failed" if any_failed else "succeeded"
    with transaction() as connection:
        connection.execute(
            "UPDATE sync_jobs SET status=?, finished_at=? WHERE id=?",
            (final_status, now_iso(), job_id),
        )
    if not any_failed:
        scan_accounts([account["id"]])
    return {"id": job_id, "status": final_status, "items": results}


def get_sync_job(job_id: str) -> dict[str, Any]:
    with read_connection() as connection:
        job = connection.execute("SELECT * FROM sync_jobs WHERE id = ?", (job_id,)).fetchone()
        items = connection.execute(
            "SELECT * FROM sync_items WHERE sync_job_id = ? ORDER BY rowid", (job_id,)
        ).fetchall()
    if job is None:
        raise AppError("SYNC_JOB_NOT_FOUND", "Sync job was not found.", 404)
    return {**dict(job), "items": [dict(item) for item in items]}


def refresh_costs() -> list[dict[str, Any]]:
    accounts = [get_account(item["id"], include_private=True) for item in list_accounts() if item["enabled"]]
    with transaction() as connection:
        for account in accounts:
            value = oci_service.read_month_to_date_cost(account["profile_name"])
            connection.execute(
                """
                INSERT INTO account_costs(
                    account_id, period_start, period_end, currency, total_cost,
                    source_updated_at, status, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id) DO UPDATE SET
                    period_start=excluded.period_start,
                    period_end=excluded.period_end,
                    currency=excluded.currency,
                    total_cost=excluded.total_cost,
                    source_updated_at=excluded.source_updated_at,
                    status=excluded.status,
                    error=excluded.error
                """,
                (
                    account["id"], value["period_start"], value["period_end"], value["currency"],
                    value["total_cost"], value["source_updated_at"], value["status"], value["error"],
                ),
            )
    return list_costs()


def list_costs() -> list[dict[str, Any]]:
    with read_connection() as connection:
        rows = connection.execute(
            """
            SELECT c.*, a.display_name
            FROM account_costs c JOIN accounts a ON a.id = c.account_id
            ORDER BY a.is_default DESC, a.display_name
            """
        ).fetchall()
    return [dict(row) for row in rows]
