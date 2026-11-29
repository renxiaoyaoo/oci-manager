from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    auth_mode: str
    api_token: str
    database_path: Path
    oci_config_path: Path
    oci_mount_path: Path
    log_level: str

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            auth_mode=os.environ.get("APP_AUTH_MODE", "token").lower(),
            api_token=os.environ.get("APP_API_TOKEN", ""),
            database_path=Path(os.environ.get("APP_DATABASE_PATH", "/data/app.db")),
            oci_config_path=Path(os.environ.get("OCI_CONFIG_PATH", "/oci/config")),
            oci_mount_path=Path(os.environ.get("OCI_MOUNT_PATH", "/oci")),
            log_level=os.environ.get("APP_LOG_LEVEL", "INFO").upper(),
        )


settings = Settings.from_env()
