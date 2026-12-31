import signal
from pathlib import Path
from unittest.mock import Mock, call

import pytest
from simple_python_app.generic_application import GenericApplication

from mqtt_screen_control import broker, main
from mqtt_screen_control.config import load_config
from mqtt_screen_control.screen import SwayError


@pytest.fixture
def app(monkeypatch):
    controller = Mock()
    client = Mock()
    client.loop_start.return_value = 0
    preflight = Mock()
    monkeypatch.setattr(main, "ScreenPowerController", controller)
    monkeypatch.setattr(main, "check_sway", preflight)
    monkeypatch.setattr(broker, "create_client", Mock(return_value=client))
    return load_config(Path("examples/config.toml")), controller, client, preflight


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_signals_close_all_resources_and_restore_handlers(app, signum):
    config, factory, client, _ = app
    previous = signal.getsignal(signum)
    lifecycle = Mock()
    lifecycle.attach_mock(factory.return_value, "controller")
    lifecycle.attach_mock(client, "client")

    def start_loop():
        signal.raise_signal(signum)
        return 0

    client.loop_start.side_effect = start_loop
    assert main.run(config) == 0
    assert signal.getsignal(signum) is previous
    assert lifecycle.mock_calls == [
        call.controller.start(),
        call.client.connect_async(config.mqtt.host, config.mqtt.port, keepalive=60),
        call.client.loop_start(),
        call.controller.close(),
        call.client.disconnect(),
        call.client.loop_stop(),
    ]


def test_monitor_failure_after_startup_is_fatal(app, caplog):
    config, factory, client, _ = app

    def start_loop():
        factory.call_args.args[1]("Sway activity monitor stopped")
        return 0

    client.loop_start.side_effect = start_loop
    assert main.run(config) == 1
    assert "Sway activity monitor stopped" in caplog.text
    factory.return_value.close.assert_called_once()
    client.disconnect.assert_called_once()
    client.loop_stop.assert_called_once()


def test_preflight_failure_skips_startup(app, caplog):
    config, factory, client, preflight = app
    preflight.side_effect = SwayError("Sway session unavailable")
    assert main.run(config) == 1
    assert "Sway session unavailable" in caplog.text
    factory.return_value.start.assert_not_called()
    client.connect_async.assert_not_called()
    factory.return_value.close.assert_called_once()


def test_mqtt_loop_start_failure(app, caplog):
    config, factory, client, _ = app
    client.loop_start.return_value = 1
    assert main.run(config) == 1
    assert "Could not start the MQTT network loop" in caplog.text
    factory.return_value.close.assert_called_once()
    client.disconnect.assert_called_once()
    client.loop_stop.assert_called_once()


def test_cli_loads_explicit_config_without_consulting_default(monkeypatch, tmp_path):
    path = tmp_path / "custom.toml"
    path.write_text('[mqtt]\nhost = "localhost"\ntopic = "desktop/one"\n')
    monkeypatch.setattr(main, "version", Mock(return_value="0.1.0"))
    monkeypatch.setattr(main, "default_config_path", Mock(side_effect=AssertionError))
    run = Mock(return_value=0)
    monkeypatch.setattr(main, "run", run)
    assert main.main(["--config", str(path)]) == 0
    run.assert_called_once_with(load_config(path))


def test_cli_reports_missing_config(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(main, "version", Mock(return_value="0.1.0"))
    run = Mock()
    monkeypatch.setattr(main, "run", run)
    assert main.main(["--config", str(tmp_path / "missing.toml")]) == 2
    assert "Cannot read configuration" in caplog.text
    run.assert_not_called()


@pytest.mark.parametrize("option", ["--help", "--version"])
def test_framework_information_commands(monkeypatch, tmp_path, capsys, option):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "version", Mock(return_value="1.2.3"))
    monkeypatch.setattr(main, "load_config", Mock(side_effect=AssertionError))
    assert issubclass(main.Application, GenericApplication)
    assert main.main([option]) == 0
    output = capsys.readouterr().out
    if option == "--help":
        assert "--config PATH" in output
        assert "--logging-config" not in output
    else:
        assert output.strip() == "mqtt-screen-control 1.2.3"
    assert not list(tmp_path.iterdir())


def test_framework_uses_xdg_toml_and_propagates_failure(app, monkeypatch, tmp_path):
    config, _, _, preflight = app
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(main, "version", Mock(return_value="0.1.0"))
    path = main.default_config_path()
    path.parent.mkdir()
    path.write_text(
        f'[mqtt]\nhost = "{config.mqtt.host}"\ntopic = "{config.mqtt.topic}"\n'
    )
    (tmp_path / "logging.yaml").write_text("invalid YAML [")
    (tmp_path / "mqtt-screen-control_config.json").write_text("invalid JSON")
    preflight.side_effect = SwayError("Sway session unavailable")
    assert main.main(["--quiet"]) == 1
    preflight.assert_called_once()
    assert not list(tmp_path.glob("*.log"))


@pytest.mark.parametrize(
    "args",
    [
        ["--config"],
        ["--confg", "other.toml"],
        ["--quiet", "--verbose"],
        ["--logging-dir", "."],
    ],
)
def test_framework_rejects_bad_options_before_startup(
    monkeypatch, tmp_path, args, caplog
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "version", Mock(return_value="0.1.0"))
    load = Mock()
    monkeypatch.setattr(main, "load_config", load)
    assert main.main(args) == 2
    load.assert_not_called()
    assert caplog.text
    assert not list(tmp_path.iterdir())
