import subprocess
from queue import Queue
from threading import Event
from unittest.mock import Mock, call

import pytest

from mqtt_screen_control import screen
from mqtt_screen_control.config import ScreenConfig


class FakeTimer:
    def __init__(self, delay, callback):
        self.delay = delay
        self.fire = callback
        self.started = False
        self.cancelled = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


class ActivityStream:
    def __init__(self):
        self.events = Queue()
        self.closed = False

    def __iter__(self):
        while (event := self.events.get()) is not None:
            line, consumed = event
            yield line
            consumed.set()

    def send(self, line):
        consumed = Event()
        self.events.put((line, consumed))
        assert consumed.wait(timeout=2)

    def stop(self):
        self.events.put(None)

    def close(self):
        self.closed = True


@pytest.fixture
def rig(monkeypatch):
    stdout = ActivityStream()
    process = Mock(stdout=stdout)
    process.poll.return_value = None
    process.terminate.side_effect = stdout.stop
    launch = Mock(return_value=process)
    run = Mock()
    monkeypatch.setattr(screen.subprocess, "Popen", launch)
    monkeypatch.setattr(screen.subprocess, "run", run)
    timers = []

    def make_timer(delay, callback):
        timer = FakeTimer(delay, callback)
        timers.append(timer)
        return timer

    monkeypatch.setattr(screen.threading, "Timer", make_timer)
    failure = Mock()
    controller = screen.ScreenPowerController(
        ScreenConfig("Some Display 123", 2.5), failure
    )
    yield controller, process, run, launch, timers, failure
    if not stdout.closed:
        stdout.stop()
        controller.close()


def assert_power(run, state):
    run.assert_called_once_with(
        ["swaymsg", f'output "Some Display 123" power {state}'],
        check=True,
        capture_output=True,
        timeout=5,
    )


def test_off_requires_idle_and_healthy_monitor(rig):
    controller, process, run, launch, timers, _ = rig
    controller.request_off()
    assert not timers
    controller.start()
    assert launch.call_args.args[0][:4] == ["swayidle", "-C", "/dev/null", "-w"]
    controller.request_off()
    assert not timers

    process.stdout.send("IDLE\n")
    controller.request_off()
    controller.request_off()
    (timer,) = timers
    assert timer.started and timer.delay == 2.5
    run.assert_not_called()
    timer.fire()
    timer.fire()
    assert_power(run, "off")


def test_activity_cancels_even_if_the_old_callback_already_started(rig):
    controller, process, run, _, timers, _ = rig
    controller.start()
    process.stdout.send("IDLE\n")
    controller.request_off()
    process.stdout.send("ACTIVE\n")
    assert timers[0].cancelled
    controller.request_off()
    assert len(timers) == 1

    process.stdout.send("IDLE\n")
    controller.request_off()
    timers[0].fire()
    run.assert_not_called()
    timers[1].fire()
    assert_power(run, "off")


def test_on_cancels_pending_off(rig):
    controller, process, run, _, timers, _ = rig
    controller.start()
    process.stdout.send("IDLE\n")
    controller.request_off()
    controller.request_on()
    assert timers[0].cancelled
    timers[0].fire()
    assert_power(run, "on")


def test_expiry_checks_process_status_even_before_eof(rig):
    controller, process, run, _, timers, _ = rig
    controller.start()
    process.stdout.send("IDLE\n")
    controller.request_off()
    process.poll.return_value = 1
    timers[0].fire()
    controller.request_off()
    assert len(timers) == 1
    run.assert_not_called()
    process.stdout.stop()


def test_monitor_eof_cancels_off_and_reports_fatal_failure(rig):
    controller, process, run, _, timers, failure = rig
    controller.start()
    process.stdout.send("IDLE\n")
    controller.request_off()
    process.stdout.stop()
    controller._monitor_thread.join(timeout=2)
    failure.assert_called_once_with("Sway activity monitor stopped")
    assert timers[0].cancelled
    timers[0].fire()
    controller.request_off()
    assert len(timers) == 1
    run.assert_not_called()


def test_shutdown_disarms_timer_and_kills_unresponsive_monitor(rig):
    controller, process, run, _, timers, failure = rig
    controller.start()
    process.stdout.send("IDLE\n")
    controller.request_off()
    process.wait.side_effect = [subprocess.TimeoutExpired("swayidle", 5), 0]
    controller.close()
    assert timers[0].cancelled
    timers[0].fire()
    controller.request_on()
    run.assert_not_called()
    process.terminate.assert_called_once()
    process.kill.assert_called_once()
    assert process.wait.call_args_list == [call(timeout=5), call()]
    assert process.stdout.closed
    failure.assert_not_called()


def test_monitor_launch_error(rig):
    controller, _, _, launch, _, _ = rig
    launch.side_effect = FileNotFoundError
    with pytest.raises(screen.SwayError, match="Could not start swayidle"):
        controller.start()


def test_power_error_is_logged(rig, caplog):
    controller, _, run, _, _, _ = rig
    run.side_effect = subprocess.CalledProcessError(
        1, ["swaymsg"], stderr="private-value"
    )
    controller.request_on()
    assert "Could not turn screen power on" in caplog.text
    assert "private-value" not in caplog.text


def test_sway_preflight(monkeypatch):
    find = Mock(side_effect=lambda binary: None if binary == "swayidle" else binary)
    run = Mock()
    monkeypatch.setattr(screen.shutil, "which", find)
    monkeypatch.setattr(screen.subprocess, "run", run)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_SOCKET", raising=False)
    with pytest.raises(screen.SwayError, match="Required executable swayidle"):
        screen.check_sway()

    find.side_effect = lambda binary: binary
    with pytest.raises(screen.SwayError, match="Wayland session is unavailable"):
        screen.check_sway()
    run.assert_not_called()

    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    run.side_effect = subprocess.CalledProcessError(1, ["swaymsg"])
    with pytest.raises(screen.SwayError, match="Cannot reach Sway IPC"):
        screen.check_sway()
    run.side_effect = None
    screen.check_sway()
    assert run.call_args.args[0] == ["swaymsg", "-t", "get_version"]
