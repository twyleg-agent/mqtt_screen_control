"""Sway session checks and synchronized screen power control."""

import logging
import os
import shutil
import subprocess
import threading
from collections.abc import Callable

from .config import ScreenConfig

logger = logging.getLogger(__name__)
SWAY_TIMEOUT = 5


class SwayError(RuntimeError):
    """A usable Sway session could not be started."""


def check_sway() -> None:
    for binary in ("swaymsg", "swayidle"):
        if shutil.which(binary) is None:
            raise SwayError(f"Required executable {binary} was not found on PATH")
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("WAYLAND_SOCKET")):
        raise SwayError("Wayland session is unavailable. Run inside your Sway session.")
    try:
        subprocess.run(
            ["swaymsg", "-t", "get_version"],
            check=True,
            capture_output=True,
            timeout=SWAY_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise SwayError(
            "Cannot reach Sway IPC. Check the Sway session environment."
        ) from error


class ScreenPowerController:
    def __init__(self, config: ScreenConfig, on_failure: Callable[[str], None]) -> None:
        self._config = config
        self._on_failure = on_failure
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._monitor: subprocess.Popen[str] | None = None
        self._monitor_thread: threading.Thread | None = None
        self._monitor_stopped = threading.Event()
        self._idle = False
        self._closed = False

    def start(self) -> None:
        # Use a private swayidle monitor independent of the user's idle policy.
        try:
            monitor = subprocess.Popen(
                [
                    "swayidle",
                    "-C",
                    "/dev/null",
                    "-w",
                    "timeout",
                    "1",
                    "printf 'IDLE\\n'",
                    "resume",
                    "printf 'ACTIVE\\n'",
                ],
                stdout=subprocess.PIPE,
                text=True,
                encoding="ascii",
                errors="replace",
            )
        except OSError as error:
            raise SwayError("Could not start swayidle") from error
        self._monitor = monitor
        thread = threading.Thread(
            target=self._watch_activity, args=(monitor,), daemon=True
        )
        thread.start()
        self._monitor_thread = thread

    def _watch_activity(self, monitor: subprocess.Popen[str]) -> None:
        assert monitor.stdout is not None
        try:
            for line in monitor.stdout:
                with self._lock:
                    self._idle = line.strip() == "IDLE"
                    if not self._idle:
                        self._cancel_off("keyboard or mouse activity")
        except OSError:
            pass
        finally:
            self._monitor_stopped.set()
            with self._lock:
                self._idle = False
                self._cancel_off("activity monitor stopped")
                if not self._closed:
                    self._on_failure("Sway activity monitor stopped")

    def _monitor_is_healthy(self) -> bool:
        return (
            self._monitor is not None
            and not self._monitor_stopped.is_set()
            and self._monitor.poll() is None
        )

    def _cancel_off(self, reason: str) -> None:
        # Clear the identity under the lock so an already queued callback is inert.
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
            logger.info("Cancelled pending screen-off: %s", reason)

    def request_off(self) -> None:
        with self._lock:
            if self._closed:
                return
            if not self._monitor_is_healthy():
                logger.warning(
                    "Ignoring OFF because the activity monitor is unavailable"
                )
                return
            if not self._idle:
                logger.info("Ignoring OFF because keyboard or mouse is active")
                return
            if self._timer is not None:
                return

            delay = self._config.off_delay_seconds
            timer = threading.Timer(delay, lambda: self._finish_off(timer))
            timer.daemon = True
            self._timer = timer
            timer.start()
            logger.info("Screen-off pending in %s seconds", delay)

    def _finish_off(self, timer: threading.Timer) -> None:
        with self._lock:
            if self._timer is not timer or self._closed:
                return
            self._timer = None
            if self._idle and self._monitor_is_healthy():
                self._set_power(False)

    def request_on(self) -> None:
        with self._lock:
            if not self._closed:
                self._cancel_off("MQTT ON")
                self._set_power(True)

    def _set_power(self, enabled: bool) -> None:
        state = "on" if enabled else "off"
        try:
            subprocess.run(
                ["swaymsg", f'output "{self._config.output}" power {state}'],
                check=True,
                capture_output=True,
                timeout=SWAY_TIMEOUT,
            )
        except (OSError, subprocess.SubprocessError):
            logger.error("Could not turn screen power %s via swaymsg", state)
        else:
            logger.info("Screen power %s", state)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._cancel_off("shutdown")

        monitor = self._monitor
        if monitor is None:
            return
        if monitor.poll() is None:
            monitor.terminate()
        try:
            monitor.wait(timeout=SWAY_TIMEOUT)
        except subprocess.TimeoutExpired:
            monitor.kill()
            monitor.wait()
        if self._monitor_thread is not None:
            self._monitor_thread.join()
        assert monitor.stdout is not None
        monitor.stdout.close()
