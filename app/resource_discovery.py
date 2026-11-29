from __future__ import annotations

import json
import os
import random
import re
import subprocess
import tempfile
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import hcl2
from hcl2.utils import SerializationOptions


PROVIDER_PATH = Path(
    os.environ.get("OCI_DISCOVERY_PROVIDER", "/usr/local/bin/terraform-provider-oci")
)
TIMEOUT_SECONDS = int(os.environ.get("OCI_DISCOVERY_SCOPE_TIMEOUT", "600"))
PARALLELISM = max(1, int(os.environ.get("OCI_DISCOVERY_PARALLELISM", "2")))
JITTER_MIN_SECONDS = max(0.0, float(os.environ.get("OCI_DISCOVERY_JITTER_MIN", "5")))
JITTER_MAX_SECONDS = max(
    JITTER_MIN_SECONDS, float(os.environ.get("OCI_DISCOVERY_JITTER_MAX", "15"))
)
OCID_PATTERN = re.compile(r"ocid1\.([a-z0-9_-]+)\.[A-Za-z0-9._-]+", re.IGNORECASE)
IGNORED_RESOURCE_TYPES = {
    "oci_core_network_security_group",
    "oci_core_network_security_group_security_rule",
    "oci_core_security_list",
    "oci_identity_authentication_policy",
    "oci_limits_quota",
}
VOLATILE_FIELDS = {
    "system_tags",
    "time_created",
    "time_updated",
    "lifecycle_state",
}
HCL_OPTIONS = SerializationOptions(
    explicit_blocks=False,
    strip_string_quotes=True,
    with_comments=False,
    with_meta=False,
)
SAFE_ERROR_CODES = (
    "NotAuthorizedOrNotFound",
    "NotAuthenticated",
    "Forbidden",
    "TooManyRequests",
    "InternalError",
    "NotFound",
)


class DiscoveryUnavailable(RuntimeError):
    pass


def _provider_environment(config: dict[str, Any], region: str) -> dict[str, str]:
    environment = os.environ.copy()
    environment.update(
        {
            "TF_VAR_tenancy_ocid": str(config["tenancy"]),
            "TF_VAR_user_ocid": str(config["user"]),
            "TF_VAR_fingerprint": str(config["fingerprint"]),
            "TF_VAR_private_key_path": str(config["key_file"]),
            "TF_VAR_region": region,
            "OCI_REGION": region,
        }
    )
    if config.get("pass_phrase"):
        environment["TF_VAR_private_key_password"] = str(config["pass_phrase"])
    return environment


@lru_cache(maxsize=1)
def supported_services() -> list[dict[str, str]]:
    if not PROVIDER_PATH.is_file():
        raise DiscoveryUnavailable("OCI Resource Discovery provider is not installed.")
    with tempfile.TemporaryDirectory(prefix="oci-discovery-services-") as directory:
        output = Path(directory) / "services.json"
        result = subprocess.run(
            [
                str(PROVIDER_PATH),
                "-command=list_export_services",
                f"-list_export_services_path={output}",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=30,
        )
        if result.returncode != 0 or not output.is_file():
            raise DiscoveryUnavailable("Unable to list OCI Resource Discovery services.")
        values = json.loads(output.read_text(encoding="utf-8"))
    return [
        {"name": str(value["Name"]), "scope": str(value["Scope"])}
        for value in values
        if value.get("Name") and value.get("Scope")
    ]


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _sanitize(item)
            for key, item in sorted(value.items())
            if key not in VOLATILE_FIELDS and key not in {"lifecycle", "depends_on"}
        }
    if isinstance(value, list):
        sanitized = [_sanitize(item) for item in value]
        if all(isinstance(item, (str, int, float, bool, type(None))) for item in sanitized):
            return sorted(sanitized, key=lambda item: json.dumps(item, sort_keys=True))
        return sanitized
    if isinstance(value, str):
        return OCID_PATTERN.sub(lambda match: f"<ocid:{match.group(1).lower()}>", value)
    return value


def _service_category(resource_type: str) -> str:
    value = resource_type.removeprefix("oci_")
    return value.split("_", 1)[0] if "_" in value else value


def _logical_name(terraform_name: str) -> str:
    return terraform_name.removeprefix("export_")


def _is_provider_managed_default(resource_type: str, attributes: dict[str, Any]) -> bool:
    return (
        resource_type == "oci_os_management_hub_software_source"
        and attributes.get("software_source_type") == "VENDOR"
    )


def _parse_directory_result(
    directory: Path,
    *,
    scope_key: str,
    region: str,
    compartment_path: str | None,
) -> tuple[list[dict[str, Any]], int]:
    items: list[dict[str, Any]] = []
    parse_errors = 0
    for path in sorted(directory.glob("*.tf")):
        try:
            with path.open(encoding="utf-8") as stream:
                document = hcl2.load(stream, serialization_options=HCL_OPTIONS)
        except Exception:
            parse_errors += 1
            continue
        for resource_block in document.get("resource", []):
            for resource_type, named_resources in resource_block.items():
                if resource_type in IGNORED_RESOURCE_TYPES:
                    continue
                for terraform_name, attributes in named_resources.items():
                    if _is_provider_managed_default(resource_type, attributes):
                        continue
                    logical_name = _logical_name(terraform_name)
                    resource_key = f"{scope_key}:{resource_type}:{logical_name}"
                    items.append(
                        {
                            "category": _service_category(resource_type),
                            "resource_type": resource_type,
                            "resource_key": resource_key,
                            "normalized": _sanitize(attributes),
                            "source_ref": {
                                "source": "oci_resource_discovery",
                                "region": region,
                                "scope": scope_key,
                                "compartment": compartment_path,
                                "terraform_name": terraform_name,
                            },
                            "sync_supported": False,
                        }
                    )
    return items, parse_errors


def parse_directory(
    directory: Path,
    *,
    scope_key: str,
    region: str,
    compartment_path: str | None,
) -> list[dict[str, Any]]:
    items, _ = _parse_directory_result(
        directory,
        scope_key=scope_key,
        region=region,
        compartment_path=compartment_path,
    )
    return items


def _export_scope(
    config: dict[str, Any],
    *,
    region: str,
    services: list[str],
    scope_key: str,
    compartment_id: str | None = None,
    compartment_path: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    with tempfile.TemporaryDirectory(prefix="oci-discovery-") as directory:
        output = Path(directory) / "output"
        output.mkdir(mode=0o700)
        log_path = Path(directory) / "provider.log"
        command = [
            str(PROVIDER_PATH),
            "-command=export",
            f"-output_path={output}",
            f"-services={','.join(services)}",
            f"-parallelism={PARALLELISM}",
            "-retry_timeout=5s",
            "-custom_api_timeout=20s",
        ]
        if compartment_id:
            command.append(f"-compartment_id={compartment_id}")
        try:
            with log_path.open("wb") as log:
                result = subprocess.run(
                    command,
                    env=_provider_environment(config, region),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=False,
                    timeout=TIMEOUT_SECONDS,
                )
        except subprocess.TimeoutExpired:
            return [], {"status": "timeout", "scope": scope_key}
        status = "ok" if result.returncode == 0 else "partial" if result.returncode == 64 else "failed"
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        error_counts = {
            code: log_text.count(code) for code in SAFE_ERROR_CODES if code in log_text
        }
        items, parse_errors = _parse_directory_result(
            output,
            scope_key=scope_key,
            region=region,
            compartment_path=compartment_path,
        )
        if parse_errors and status == "ok":
            status = "partial"
        return items, {
            "status": status,
            "scope": scope_key,
            "count": len(items),
            "parse_errors": parse_errors,
            "error_counts": error_counts,
        }


def discover_profile(
    config: dict[str, Any],
    regions: list[str],
    compartments: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    services = supported_services()
    tenancy_services = sorted(value["name"] for value in services if value["scope"] == "tenancy")
    compartment_services = sorted(
        value["name"] for value in services if value["scope"] == "compartment"
    )
    items: dict[tuple[str, str], dict[str, Any]] = {}
    scopes: list[dict[str, Any]] = []

    def pace_next_scope() -> None:
        if scopes and JITTER_MAX_SECONDS:
            time.sleep(random.uniform(JITTER_MIN_SECONDS, JITTER_MAX_SECONDS))

    pace_next_scope()
    tenancy_items, tenancy_status = _export_scope(
        config,
        region=str(config["region"]),
        services=tenancy_services,
        scope_key="tenancy",
    )
    scopes.append(tenancy_status)
    for item in tenancy_items:
        items[(item["resource_type"], item["resource_key"])] = item

    for region in sorted(set(regions)):
        region_key = "home" if region == config["region"] else region
        for compartment_id, compartment_path in compartments.items():
            scope_key = f"{region_key}:{compartment_path}"
            pace_next_scope()
            discovered, scope_status = _export_scope(
                config,
                region=region,
                services=compartment_services,
                scope_key=scope_key,
                compartment_id=compartment_id,
                compartment_path=compartment_path,
            )
            scopes.append(scope_status)
            for item in discovered:
                items[(item["resource_type"], item["resource_key"])] = item

    failed = sum(value["status"] in {"failed", "timeout"} for value in scopes)
    partial = sum(value["status"] == "partial" for value in scopes)
    status = "ok" if not failed and not partial else "partial" if items else "unavailable"
    return list(items.values()), {
        "status": status,
        "count": len(items),
        "supported_services": len(services),
        "scopes": len(scopes),
        "failed_scopes": failed,
        "partial_scopes": partial,
        "details": scopes,
    }
