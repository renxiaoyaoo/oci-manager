from __future__ import annotations

import configparser
import io
import os
import re
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import oci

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
