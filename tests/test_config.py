from pathlib import Path

import pytest

from mqtt_screen_control.config import (
    ConfigError,
    MqttConfig,
    ScreenConfig,
    default_config_path,
    load_config,
)


def test_example():
    config = load_config(Path("examples/config.toml"))
    assert config.mqtt == MqttConfig(
        "mqtt.example.invalid", 1883, "desktop/example/screen/control"
    )
    assert config.screen == ScreenConfig("*", 10)


def test_defaults_and_fractional_delay(tmp_path):
    path = tmp_path / "custom.toml"
    path.write_text('[mqtt]\nhost = "::1"\ntopic = "desktop/one"\n')
    assert load_config(path).mqtt.port == 1883
    assert load_config(path).screen == ScreenConfig("*", 10)
    with path.open("a") as file:
        file.write('[screen]\noutput = "Some Display 123"\noff_delay_seconds = 0.25\n')
    assert load_config(path).screen == ScreenConfig("Some Display 123", 0.25)


@pytest.mark.parametrize("value", [None, "", "relative", "/opt/config"])
def test_default_config_path(monkeypatch, tmp_path, value):
    monkeypatch.setenv("HOME", str(tmp_path))
    if value is None:
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", value)
    base = Path(value) if value == "/opt/config" else tmp_path / ".config"
    assert default_config_path() == base / "mqtt-screen-control/config.toml"


@pytest.mark.parametrize(
    ("host", "topic", "extra", "error"),
    [
        ('""', '"desktop/one"', "", "mqtt.host"),
        ('"mqtt://example.invalid"', '"desktop/one"', "", "mqtt.host"),
        ('"localhost:1883"', '"desktop/one"', "", "mqtt.host"),
        ('"localhost"', '"desktop/+"', "", "mqtt.topic"),
        ('"localhost"', '"$share/group/desktop/one"', "", "mqtt.topic"),
        ('"localhost"', '"desktop/one"', "port = true", "mqtt.port"),
        ('"localhost"', '"desktop/one"', "port = 65536", "mqtt.port"),
        (
            '"localhost"',
            '"desktop/one"',
            'password = "private-value"',
            "Unknown setting",
        ),
        (
            '"localhost"',
            '"desktop/one"',
            '[screen]\noutput = "DP-1; exit"',
            "screen.output",
        ),
        (
            '"localhost"',
            '"desktop/one"',
            "[screen]\noff_delay_seconds = 0",
            "screen.off_delay_seconds",
        ),
        (
            '"localhost"',
            '"desktop/one"',
            "[screen]\noff_delay_seconds = inf",
            "screen.off_delay_seconds",
        ),
        (
            '"localhost"',
            '"desktop/one"',
            "[screen]\noff_delay_seconds = nan",
            "screen.off_delay_seconds",
        ),
        (
            '"localhost"',
            '"desktop/one"',
            "[screen]\noff_delay_seconds = true",
            "screen.off_delay_seconds",
        ),
    ],
)
def test_invalid_config(tmp_path, host, topic, extra, error):
    path = tmp_path / "config.toml"
    path.write_text(f"[mqtt]\nhost = {host}\ntopic = {topic}\n{extra}\n")
    with pytest.raises(ConfigError, match=error) as failure:
        load_config(path)
    assert "private-value" not in str(failure.value)


def test_unreadable_or_malformed_config(tmp_path):
    path = tmp_path / "config.toml"
    with pytest.raises(ConfigError, match="Cannot read configuration"):
        load_config(path)
    path.write_bytes(b"[mqtt\nprivate-value\xff")
    with pytest.raises(ConfigError, match="Invalid UTF-8 TOML") as failure:
        load_config(path)
    assert "private-value" not in str(failure.value)
