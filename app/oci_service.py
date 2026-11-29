from __future__ import annotations

import configparser
import io
import json
import os
import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import oci

from . import resource_discovery
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from .settings import settings


class OciOperationError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ManagedProfileReceipt:
    config_before: bytes | None
    key_path: Path


_PROFILE_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


def _atomic_write(path: Path, content: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        path.chmod(0o600)
    finally:
        temporary.unlink(missing_ok=True)


def _credential_values(config_text: str) -> dict[str, str]:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(config_text)
    except configparser.Error as exc:
        raise OciOperationError("OCI_CONFIG_INVALID", f"配置格式无效：{exc}") from exc

    defaults = dict(parser.defaults())
    sections = parser.sections()
    if defaults and sections:
        raise OciOperationError("OCI_CONFIG_INVALID", "一次只能粘贴一个 OCI Profile。")
    if defaults:
        values = defaults
    elif len(sections) == 1:
        values = dict(parser[sections[0]])
    else:
        raise OciOperationError("OCI_CONFIG_INVALID", "请粘贴一个完整的 OCI Profile 配置段。")

    required = ("user", "fingerprint", "tenancy", "region")
    missing = [key for key in required if not values.get(key, "").strip()]
    if missing:
        raise OciOperationError(
            "OCI_CONFIG_INVALID", f"配置缺少必填项：{', '.join(missing)}。"
        )
    if values.get("pass_phrase"):
        raise OciOperationError("OCI_KEY_ENCRYPTED", "暂不支持带口令的 OCI 私钥。")
    return {key: values[key].strip() for key in required}


def save_managed_profile(
    profile_name: str, config_text: str, private_key_pem: str
) -> ManagedProfileReceipt:
    if not _PROFILE_NAME.fullmatch(profile_name):
        raise OciOperationError("OCI_PROFILE_INVALID", "Profile 名称只能包含字母、数字、点、下划线和短横线。")
    values = _credential_values(config_text)
    try:
        key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
    except (TypeError, ValueError) as exc:
        raise OciOperationError("OCI_KEY_INVALID", "PEM 私钥无效，或该私钥需要口令。") from exc
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise OciOperationError("OCI_KEY_INVALID", "OCI 私钥必须是至少 2048 位的 RSA 密钥。")

    mount_path = settings.oci_mount_path
    config_path = settings.oci_config_path
    keys_path = mount_path / "keys"
    try:
        mount_path.mkdir(parents=True, exist_ok=True, mode=0o700)
        keys_path.mkdir(parents=True, exist_ok=True, mode=0o700)
        keys_path.chmod(0o700)
    except OSError as exc:
        raise OciOperationError("OCI_STORAGE_UNAVAILABLE", "OCI 凭据目录不可写。") from exc

    existing_profiles = list_profiles()
    if profile_name in existing_profiles:
        raise OciOperationError("OCI_PROFILE_EXISTS", "该 Profile 名称已存在，请换一个名称。")
    key_path = keys_path / f"{profile_name}.pem"
    if key_path.exists():
        raise OciOperationError("OCI_PROFILE_EXISTS", "该 Profile 的密钥文件已存在，请换一个名称。")

    config_before = config_path.read_bytes() if config_path.exists() else None
    existing_text = config_before.decode("utf-8") if config_before else ""
    prefix = existing_text.rstrip() + ("\n\n" if existing_text.strip() else "")
    block = (
        f"[{profile_name}]\n"
        f"user={values['user']}\n"
        f"fingerprint={values['fingerprint']}\n"
        f"tenancy={values['tenancy']}\n"
        f"region={values['region']}\n"
        f"key_file={key_path}\n"
    )
    key_content = private_key_pem.strip().encode("utf-8") + b"\n"
    try:
        _atomic_write(key_path, key_content)
        _atomic_write(config_path, (prefix + block).encode("utf-8"))
    except OSError as exc:
        key_path.unlink(missing_ok=True)
        raise OciOperationError("OCI_STORAGE_UNAVAILABLE", "保存 OCI 凭据失败。") from exc
    return ManagedProfileReceipt(config_before=config_before, key_path=key_path)


def rollback_managed_profile(receipt: ManagedProfileReceipt) -> None:
    receipt.key_path.unlink(missing_ok=True)
    if receipt.config_before is None:
        settings.oci_config_path.unlink(missing_ok=True)
    else:
        _atomic_write(settings.oci_config_path, receipt.config_before)


def export_profile_bundle(profile_name: str) -> bytes:
    config = load_profile(profile_name)
    key_path = Path(config["key_file"]).resolve()
    mount_path = settings.oci_mount_path.resolve()
    if not key_path.is_relative_to(mount_path) or not key_path.is_file():
        raise OciOperationError("OCI_KEY_UNAVAILABLE", "该 Profile 的私钥不在可导出凭据目录中。")
    try:
        private_key = key_path.read_bytes()
    except OSError as exc:
        raise OciOperationError("OCI_KEY_UNAVAILABLE", "无法读取该 Profile 的私钥。") from exc

    exported_key_name = f"{profile_name}.pem"
    lines = [
        f"[{profile_name}]",
        f"user={config['user']}",
        f"fingerprint={config['fingerprint']}",
        f"tenancy={config['tenancy']}",
        f"region={config['region']}",
        f"key_file=./{exported_key_name}",
    ]
    if config.get("pass_phrase"):
        lines.append(f"pass_phrase={config['pass_phrase']}")
    config_content = ("\n".join(lines) + "\n").encode("utf-8")
    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("config", config_content)
        archive.writestr(exported_key_name, private_key)
    return bundle.getvalue()


def export_profiles_bundle(profile_names: list[str]) -> bytes:
    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for profile_name in profile_names:
            with zipfile.ZipFile(io.BytesIO(export_profile_bundle(profile_name))) as profile_archive:
                for member_name in profile_archive.namelist():
                    archive.writestr(
                        f"{profile_name}/{member_name}",
                        profile_archive.read(member_name),
                    )
    return bundle.getvalue()


def _service_error(exc: Exception) -> OciOperationError:
    if isinstance(exc, oci.exceptions.ServiceError):
        if exc.status == 401:
            code = "OCI_AUTH_FAILED"
        elif exc.status == 404:
            code = "OCI_NOT_FOUND_OR_FORBIDDEN"
        elif exc.status == 429:
            code = "OCI_RATE_LIMITED"
        else:
            code = "OCI_SERVICE_ERROR"
        return OciOperationError(code, f"OCI {exc.status} {exc.code}: {exc.message}")
    if isinstance(exc, (oci.exceptions.ConfigFileNotFound, oci.exceptions.InvalidConfig)):
        return OciOperationError("OCI_CONFIG_INVALID", str(exc))
    return OciOperationError("OCI_CLIENT_ERROR", str(exc))


def load_profile(profile_name: str) -> dict[str, Any]:
    try:
        parser = configparser.ConfigParser(interpolation=None)
        if not settings.oci_config_path.is_file():
            raise oci.exceptions.ConfigFileNotFound(str(settings.oci_config_path))
        parser.read(settings.oci_config_path)
        if profile_name == "DEFAULT":
            config = dict(parser.defaults())
        elif profile_name in parser:
            config = dict(parser[profile_name])
        else:
            raise oci.exceptions.InvalidConfig({"profile": f"Profile {profile_name} was not found"})
        key_file = Path(config.get("key_file", ""))
        if key_file and not key_file.exists():
            mounted_candidate = settings.oci_mount_path / key_file.name
            if mounted_candidate.is_file():
                config["key_file"] = str(mounted_candidate)
        oci.config.validate_config(config)
        return config
    except Exception as exc:  # OCI exposes several config-specific subclasses.
        raise _service_error(exc) from exc


def list_profiles() -> list[str]:
    parser = configparser.ConfigParser(interpolation=None)
    if not settings.oci_config_path.is_file():
        return []
    parser.read(settings.oci_config_path)
    profiles = list(parser.sections())
    if parser.defaults():
        profiles.insert(0, "DEFAULT")
    return sorted(set(profiles), key=lambda value: (value != "DEFAULT", value.lower()))


def connection_test(profile_name: str) -> dict[str, Any]:
    config = load_profile(profile_name)
    try:
        identity = oci.identity.IdentityClient(config)
        tenancy = identity.get_tenancy(config["tenancy"]).data
        subscriptions = oci.pagination.list_call_get_all_results(
            identity.list_region_subscriptions, config["tenancy"]
        ).data
        regions = sorted(
            {
                item.region_name
                for item in subscriptions
                if getattr(item, "status", "READY") in {"READY", "IN_PROGRESS"}
            }
        )
        return {
            "tenancy_id": tenancy.id,
            "tenancy_name": tenancy.name,
            "home_region": config["region"],
            "regions": regions or [config["region"]],
            "user_id": config["user"],
            "fingerprint": config["fingerprint"],
        }
    except Exception as exc:
        raise _service_error(exc) from exc


def _to_dict(value: Any) -> Any:
    return oci.util.to_dict(value)


def _strip_none(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _strip_none(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_strip_none(item) for item in value]
    return value


def _canonical_sort(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        (_strip_none(value) for value in values),
        key=lambda value: json.dumps(value, sort_keys=True, separators=(",", ":")),
    )


def normalize_security_list(value: Any) -> dict[str, Any]:
    data = _to_dict(value)
    return {
        "ingress_security_rules": _canonical_sort(data.get("ingress_security_rules", [])),
        "egress_security_rules": _canonical_sort(data.get("egress_security_rules", [])),
    }


def normalize_nsg_rules(values: list[Any]) -> dict[str, Any]:
    rules = [_to_dict(value) for value in values]
    ingress = [rule for rule in rules if rule.get("direction") == "INGRESS"]
    egress = [rule for rule in rules if rule.get("direction") == "EGRESS"]
    for rule in ingress + egress:
        rule.pop("id", None)
        rule.pop("time_created", None)
    return {"ingress_security_rules": _canonical_sort(ingress), "egress_security_rules": _canonical_sort(egress)}


def _compartment_map(identity: Any, tenancy_id: str) -> dict[str, str]:
    compartments = oci.pagination.list_call_get_all_results(
        identity.list_compartments,
        tenancy_id,
        compartment_id_in_subtree=True,
        access_level="ACCESSIBLE",
        lifecycle_state="ACTIVE",
    ).data
    by_id = {item.id: item for item in compartments}
    by_id[tenancy_id] = None

    def path_for(compartment_id: str) -> str:
        if compartment_id == tenancy_id:
            return "/"
        names: list[str] = []
        seen: set[str] = set()
        current = by_id.get(compartment_id)
        while current is not None and current.id not in seen:
            seen.add(current.id)
            names.append(current.name)
            current = by_id.get(current.compartment_id)
        return "/" + "/".join(reversed(names))

    return {compartment_id: path_for(compartment_id) for compartment_id in by_id}


def _item(
    category: str,
    resource_type: str,
    resource_key: str,
    normalized: Any,
    source_ref: dict[str, Any],
    sync_supported: bool = False,
) -> dict[str, Any]:
    return {
        "category": category,
        "resource_type": resource_type,
        "resource_key": resource_key,
        "normalized": normalized,
        "source_ref": source_ref,
        "sync_supported": sync_supported,
    }


def _vcn_resource_key(
    region: str,
    home_region: str,
    compartment_path: str,
    vcn_name: str,
    vcn_count: int,
) -> str:
    region_key = "home" if region == home_region else region
    vcn_key = "single" if vcn_count == 1 else vcn_name
    return f"{region_key}:{compartment_path}:vcn:{vcn_key}"


def scan_profile(profile_name: str, regions: list[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    config = load_profile(profile_name)
    items: list[dict[str, Any]] = []
    components: dict[str, Any] = {}
    identity = oci.identity.IdentityClient(config)
    tenancy_id = config["tenancy"]

    try:
        policy = identity.get_authentication_policy(tenancy_id).data
        normalized = _strip_none(_to_dict(policy))
        for field in ("compartment_id",):
            normalized.pop(field, None)
        items.append(
            _item(
                "identity_security",
                "authentication_policy",
                "tenancy/authentication-policy",
                normalized,
                {"tenancy_id": tenancy_id, "region": config["region"]},
                False,
            )
        )
        components["authentication_policy"] = {"status": "ok", "count": 1}
    except Exception as exc:
        error = _service_error(exc)
        components["authentication_policy"] = {"status": "unavailable", "error": error.code}

    try:
        compartments = _compartment_map(identity, tenancy_id)
        components["compartments"] = {"status": "ok", "count": len(compartments)}
    except Exception as exc:
        error = _service_error(exc)
        compartments = {tenancy_id: "/"}
        components["compartments"] = {"status": "partial", "error": error.code}

    network_count = 0
    network_errors: list[dict[str, str]] = []
    for region in regions:
        regional_config = dict(config)
        regional_config["region"] = region
        core = oci.core.VirtualNetworkClient(regional_config)
        for compartment_id, compartment_path in compartments.items():
            try:
                vcns = oci.pagination.list_call_get_all_results(
                    core.list_vcns, compartment_id, lifecycle_state="AVAILABLE"
                ).data
                for vcn in vcns:
                    vcn_key = _vcn_resource_key(
                        region,
                        config["region"],
                        compartment_path,
                        vcn.display_name,
                        len(vcns),
                    )
                    security_lists = oci.pagination.list_call_get_all_results(
                        core.list_security_lists, compartment_id, vcn_id=vcn.id
                    ).data
                    for security_list in security_lists:
                        list_key = (
                            "default"
                            if security_list.id == getattr(vcn, "default_security_list_id", None)
                            else security_list.display_name
                        )
                        key = f"{vcn_key}:security-list:{list_key}"
                        items.append(
                            _item(
                                "network_security",
                                "security_list",
                                key,
                                normalize_security_list(security_list),
                                {"region": region, "resource_id": security_list.id},
                                True,
                            )
                        )
                        network_count += 1
                    nsgs = oci.pagination.list_call_get_all_results(
                        core.list_network_security_groups,
                        compartment_id=compartment_id,
                        vcn_id=vcn.id,
                    ).data
                    for nsg in nsgs:
                        rules = oci.pagination.list_call_get_all_results(
                            core.list_network_security_group_security_rules, nsg.id
                        ).data
                        key = f"{vcn_key}:nsg:{nsg.display_name}"
                        items.append(
                            _item(
                                "network_security",
                                "network_security_group",
                                key,
                                normalize_nsg_rules(rules),
                                {"region": region, "resource_id": nsg.id},
                                False,
                            )
                        )
                        network_count += 1
            except Exception as exc:
                error = _service_error(exc)
                network_errors.append(
                    {"region": region, "compartment": compartment_path, "error": error.code}
                )
    components["network_security"] = {
        "status": "partial" if network_errors else "ok",
        "count": network_count,
        "errors": network_errors[:20],
    }

    try:
        quotas = oci.limits.QuotasClient(config)
        quota_count = 0
        for compartment_id, compartment_path in compartments.items():
            values = oci.pagination.list_call_get_all_results(
                quotas.list_quotas, compartment_id
            ).data
            for quota in values:
                normalized = _strip_none(_to_dict(quota))
                for field in ("id", "compartment_id", "time_created", "lifecycle_state"):
                    normalized.pop(field, None)
                key = f"{compartment_path}:quota:{quota.name}"
                items.append(
                    _item(
                        "quota",
                        "quota",
                        key,
                        normalized,
                        {"region": config["region"], "resource_id": quota.id},
                        False,
                    )
                )
                quota_count += 1
        components["quotas"] = {"status": "ok", "count": quota_count}
    except Exception as exc:
        error = _service_error(exc)
        components["quotas"] = {"status": "unavailable", "error": error.code}

    try:
        discovered, discovery_status = resource_discovery.discover_profile(
            config, regions, compartments
        )
        items.extend(discovered)
        components["resource_discovery"] = discovery_status
    except resource_discovery.DiscoveryUnavailable:
        components["resource_discovery"] = {
            "status": "unavailable",
            "error": "DISCOVERY_PROVIDER_UNAVAILABLE",
        }
    except Exception:
        components["resource_discovery"] = {
            "status": "unavailable",
            "error": "DISCOVERY_FAILED",
        }

    return items, components


def _port_range(data: dict[str, Any] | None) -> Any:
    if not data:
        return None
    return oci.core.models.PortRange(min=data.get("min"), max=data.get("max"))


def _tcp_options(data: dict[str, Any] | None) -> Any:
    if not data:
        return None
    return oci.core.models.TcpOptions(
        destination_port_range=_port_range(data.get("destination_port_range")),
        source_port_range=_port_range(data.get("source_port_range")),
    )


def _udp_options(data: dict[str, Any] | None) -> Any:
    if not data:
        return None
    return oci.core.models.UdpOptions(
        destination_port_range=_port_range(data.get("destination_port_range")),
        source_port_range=_port_range(data.get("source_port_range")),
    )


def _icmp_options(data: dict[str, Any] | None) -> Any:
    if not data:
        return None
    return oci.core.models.IcmpOptions(type=data.get("type"), code=data.get("code"))


def _ingress_rule(data: dict[str, Any]) -> Any:
    return oci.core.models.IngressSecurityRule(
        protocol=data["protocol"],
        source=data["source"],
        source_type=data.get("source_type"),
        is_stateless=data.get("is_stateless"),
        description=data.get("description"),
        tcp_options=_tcp_options(data.get("tcp_options")),
        udp_options=_udp_options(data.get("udp_options")),
        icmp_options=_icmp_options(data.get("icmp_options")),
    )


def _egress_rule(data: dict[str, Any]) -> Any:
    return oci.core.models.EgressSecurityRule(
        protocol=data["protocol"],
        destination=data["destination"],
        destination_type=data.get("destination_type"),
        is_stateless=data.get("is_stateless"),
        description=data.get("description"),
        tcp_options=_tcp_options(data.get("tcp_options")),
        udp_options=_udp_options(data.get("udp_options")),
        icmp_options=_icmp_options(data.get("icmp_options")),
    )


def sync_security_list(
    profile_name: str,
    source_ref: dict[str, Any],
    expected_current: dict[str, Any],
    desired: dict[str, Any],
) -> dict[str, Any]:
    config = load_profile(profile_name)
    config["region"] = source_ref["region"]
    client = oci.core.VirtualNetworkClient(config)
    resource_id = source_ref["resource_id"]
    try:
        current_response = client.get_security_list(resource_id)
        current = normalize_security_list(current_response.data)
        if current != expected_current:
            raise OciOperationError(
                "CONCURRENT_MODIFICATION",
                "Target Security List changed after the comparison was created.",
            )
        details = oci.core.models.UpdateSecurityListDetails(
            display_name=current_response.data.display_name,
            ingress_security_rules=[
                _ingress_rule(rule) for rule in desired.get("ingress_security_rules", [])
            ],
            egress_security_rules=[
                _egress_rule(rule) for rule in desired.get("egress_security_rules", [])
            ],
        )
        update_response = client.update_security_list(
            resource_id,
            details,
            if_match=current_response.headers.get("etag"),
        )
        verified = normalize_security_list(client.get_security_list(resource_id).data)
        if verified != desired:
            raise OciOperationError("VERIFY_FAILED", "OCI accepted the update but verification differs.")
        return {"verified": True, "opc_request_id": update_response.headers.get("opc-request-id")}
    except OciOperationError:
        raise
    except Exception as exc:
        raise _service_error(exc) from exc


def read_month_to_date_cost(profile_name: str) -> dict[str, Any]:
    config = load_profile(profile_name)
    now = datetime.now(UTC)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    try:
        client = oci.usage_api.UsageapiClient(config)
        details = oci.usage_api.models.RequestSummarizedUsagesDetails(
            tenant_id=config["tenancy"],
            time_usage_started=start,
            time_usage_ended=end,
            granularity="DAILY",
            query_type="COST",
            is_aggregate_by_time=True,
        )
        response = client.request_summarized_usages(details)
        values = getattr(response.data, "items", []) or []
        amounts = [float(item.computed_amount or 0) for item in values]
        currencies = [item.currency for item in values if getattr(item, "currency", None)]
        return {
            "period_start": start.isoformat().replace("+00:00", "Z"),
            "period_end": end.isoformat().replace("+00:00", "Z"),
            "currency": currencies[0] if currencies else None,
            "total_cost": round(sum(amounts), 8),
            "source_updated_at": now.isoformat().replace("+00:00", "Z"),
            "status": "ok",
            "error": None,
        }
    except Exception as exc:
        error = _service_error(exc)
        return {
            "period_start": start.isoformat().replace("+00:00", "Z"),
            "period_end": end.isoformat().replace("+00:00", "Z"),
            "currency": None,
            "total_cost": None,
            "source_updated_at": now.isoformat().replace("+00:00", "Z"),
            "status": "unavailable",
            "error": error.code,
        }
