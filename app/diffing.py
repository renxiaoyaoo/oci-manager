from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def stable_id(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


def compare_items(
    baseline_scan_id: str,
    target_scan_id: str,
    target_account_id: str,
    baseline_items: list[dict[str, Any]],
    target_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    def index(items: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
        return {(item["resource_type"], item["resource_key"]): item for item in items}

    baseline = index(baseline_items)
    target = index(target_items)
    result: list[dict[str, Any]] = []
    for key in sorted(set(baseline) | set(target)):
        left = baseline.get(key)
        right = target.get(key)
        left_value = left["normalized"] if left else None
        right_value = right["normalized"] if right else None
        if canonical_json(left_value) == canonical_json(right_value):
            continue
        if left is None:
            change_type = "extra"
        elif right is None:
            change_type = "missing"
        else:
            change_type = "changed"
        sync_supported = bool(
            left
            and right
            and left.get("sync_supported")
            and right.get("sync_supported")
            and left["resource_type"] == "security_list"
        )
        difference_id = stable_id(
            baseline_scan_id,
            target_scan_id,
            target_account_id,
            key[0],
            key[1],
        )
        result.append(
            {
                "id": difference_id,
                "target_account_id": target_account_id,
                "category": (left or right)["category"],
                "resource_type": key[0],
                "resource_key": key[1],
                "change_type": change_type,
                "baseline_value": left_value,
                "target_value": right_value,
                "baseline_source_ref": left.get("source_ref") if left else None,
                "target_source_ref": right.get("source_ref") if right else None,
                "sync_supported": sync_supported,
                "baseline_scan_id": baseline_scan_id,
                "target_scan_id": target_scan_id,
            }
        )
    return result

