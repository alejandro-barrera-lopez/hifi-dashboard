from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
import json
import os
import re

from pydantic import BaseModel, Field, field_validator, model_validator

VERSION = "0.3.0"
_COMMIT = re.compile(r"[a-f0-9]{7,40}")


class Settings(BaseModel):
    mode: Literal["demo", "live"] = "demo"
    device_name: str = "HiFi Audio"
    device_id: str = "hifi-audio"
    soloist_path: str = "/usr/local/bin/soloist"
    soloist_ws_url: str = "ws://127.0.0.1:8765"
    mpd_host: str = "127.0.0.1"
    mpd_port: int = Field(default=6600, ge=1, le=65535)
    alsa_hw_params: Path = Path("/proc/asound/U192k/pcm0p/sub0/hw_params")
    sink_name: str = "hifi_behringer"
    dac_name: str = "Behringer UMC202HD"
    dac_physical_bits: int = Field(default=24, ge=1, le=64)
    timeout_seconds: float = Field(default=1.5, gt=0, le=30)
    frontend_dist: Path = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    allowed_origin: str | None = None
    live_controls: bool = False
    operators: tuple[str, ...] = ()
    build_commit: str | None = None
    dashboard_service: str = "hifi-dashboard.service"
    bluetooth_socket: Path | None = None
    bluetooth_agent_timeout_seconds: float = Field(default=4.5, gt=0, le=5)
    arbitration_enabled: bool = False
    arbitration_policy_file: Path | None = None

    @field_validator("bluetooth_socket", "arbitration_policy_file")
    @classmethod
    def validate_absolute_path(cls, path: Path | None) -> Path | None:
        if path is not None and (not path.is_absolute() or "\0" in str(path)):
            raise ValueError("expected an absolute local path")
        return path

    @field_validator("operators", mode="before")
    @classmethod
    def parse_operators(cls, identities):
        if isinstance(identities, str):
            identities = () if not identities.strip() else identities.split(",")
        if not isinstance(identities, (list, tuple)) or any(
            not isinstance(identity, str)
            or not re.fullmatch(r"[a-zA-Z0-9._+%'-]+@[a-zA-Z0-9.-]+", identity.strip())
            for identity in identities
        ):
            raise ValueError("expected comma-separated Tailscale login names")
        return tuple(identity.strip() for identity in identities)

    @field_validator("dashboard_service")
    @classmethod
    def validate_service(cls, name: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,190}\.service", name):
            raise ValueError("expected a systemd user service name")
        return name

    @field_validator("build_commit")
    @classmethod
    def validate_commit(cls, commit: str | None) -> str | None:
        if commit is not None and not _COMMIT.fullmatch(commit):
            raise ValueError("expected a hexadecimal Git commit")
        return commit

    @field_validator("allowed_origin")
    @classmethod
    def validate_origin(cls, origin: str | None) -> str | None:
        if origin is not None:
            parts = urlsplit(origin)
            if (
                parts.scheme not in {"http", "https"}
                or not parts.hostname
                or parts.username is not None
                or parts.password is not None
                or origin != f"{parts.scheme}://{parts.netloc}"
            ):
                raise ValueError("expected a single HTTP(S) origin with no path")
        return origin

    @model_validator(mode="after")
    def validate_live_controls(self) -> "Settings":
        if self.live_controls and (
            self.mode != "live" or not self.operators or not (self.allowed_origin or "").startswith("https://")
        ):
            raise ValueError("live controls require live mode, explicit operators, and an HTTPS origin")
        if self.live_controls:
            socket = urlsplit(self.soloist_ws_url)
            if (
                self.mpd_host not in {"127.0.0.1", "::1", "localhost"}
                or socket.scheme != "ws" or socket.hostname not in {"127.0.0.1", "::1", "localhost"}
                or socket.username is not None or socket.password is not None
            ):
                raise ValueError("live player controls require local MPD and Soloist endpoints")
        return self

    def resolved_commit(self) -> str | None:
        if self.build_commit:
            return self.build_commit
        try:
            with (self.frontend_dist / "build-info.json").open(encoding="utf-8") as file:
                metadata = json.loads(file.read(1024))
            commit = metadata.get("commit") if isinstance(metadata, dict) else None
            return commit if isinstance(commit, str) and _COMMIT.fullmatch(commit) else None
        except (OSError, ValueError):
            return None

    @classmethod
    def from_env(cls) -> "Settings":
        config = {}
        for field in cls.model_fields:
            name = f"HIFI_{field.upper()}"
            if name in os.environ:
                config[field] = os.environ[name]
        return cls.model_validate(config)
