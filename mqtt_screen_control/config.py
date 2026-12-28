"""Load and validate the user's TOML configuration."""

import os
import tomllib
from dataclasses import dataclass
from ipaddress import IPv6Address
from pathlib import Path
from threading import TIMEOUT_MAX


class ConfigError(ValueError):
    """The configuration could not be loaded or validated."""


@dataclass(frozen=True)
class MqttConfig:
    host: str
    port: int
    topic: str


@dataclass(frozen=True)
class ScreenConfig:
    output: str
    off_delay_seconds: float


@dataclass(frozen=True)
class Config:
    mqtt: MqttConfig
    screen: ScreenConfig


def default_config_path() -> Path:
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    if not config_home.is_absolute():
        config_home = Path.home() / ".config"
    return config_home / "mqtt-screen-control" / "config.toml"


def _validate_host(host: object) -> str:
    error = ConfigError("mqtt.host must be a hostname or IP address without a port")
    if not isinstance(host, str) or not host:
        raise error
    if ":" in host:
        try:
            IPv6Address(host)
        except ValueError as cause:
            raise error from cause
        if any(
            char.isspace() or not char.isprintable() or char in "/@?#[]"
            for char in host
        ):
            raise error
    elif any(not (char.isalnum() or char in "-._") for char in host):
        raise error
    return host


def load_config(path: Path) -> Config:
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except OSError as error:
        raise ConfigError(
            f"Cannot read configuration {path}: {error.strerror}"
        ) from error
    except (ValueError, RecursionError) as error:
        raise ConfigError(f"Invalid UTF-8 TOML in {path}") from error

    if data.keys() - {"mqtt", "screen"}:
        raise ConfigError("Only [mqtt] and [screen] are supported")
    mqtt = data.get("mqtt")
    screen = data.get("screen", {})
    if not isinstance(mqtt, dict):
        raise ConfigError("Expected an [mqtt] table")
    if not isinstance(screen, dict):
        raise ConfigError("Expected a [screen] table")
    if mqtt.keys() - {"host", "port", "topic"}:
        raise ConfigError("Unknown setting in [mqtt]")
    if screen.keys() - {"output", "off_delay_seconds"}:
        raise ConfigError("Unknown setting in [screen]")

    host = _validate_host(mqtt.get("host"))
    port = mqtt.get("port", 1883)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ConfigError("mqtt.port must be an integer from 1 to 65535")
    topic = mqtt.get("topic")
    if (
        not isinstance(topic, str)
        or not topic.strip()
        or len(topic.encode("utf-8")) > 65535
        or any(char in topic for char in "+#\0")
        or topic.startswith("$share/")
    ):
        raise ConfigError("mqtt.topic must be a single MQTT topic without wildcards")

    output = screen.get("output", "*")
    if (
        not isinstance(output, str)
        or not output.strip()
        or any(
            not char.isprintable() or char in {",", ";", '"', "'", "\\"}
            for char in output
        )
    ):
        raise ConfigError(
            "screen.output must be a Sway output name, identifier, or * without command delimiters"
        )
    delay = screen.get("off_delay_seconds", 10)
    if type(delay) not in (int, float) or not 0 < delay <= TIMEOUT_MAX:
        raise ConfigError(
            "screen.off_delay_seconds must be a positive number within the timer range"
        )

    return Config(MqttConfig(host, port, topic), ScreenConfig(output, float(delay)))
