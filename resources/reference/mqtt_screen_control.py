#!/usr/bin/env python3

import logging
import subprocess
import threading

import paho.mqtt.client as mqtt


MQTT_HOST = "mqtt.example.invalid"
MQTT_PORT = 1883
MQTT_TOPIC = "desktop/example/screen/control"

SWAY_OUTPUT = "*"
# An OFF request needs this much time without keyboard or mouse activity.
SCREEN_OFF_DELAY_SECONDS = 10


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

logger = logging.getLogger(__name__)


class ScreenPowerController:
    def __init__(self):
        self._lock = threading.Lock()
        self._timer = None
        self._monitor = None
        self._monitor_thread = None
        self._idle = False
        self._closed = False

    def start(self):
        # Swayidle reports seat activity under Wayland without reading input
        # devices directly. Ignore the user's swayidle config for this monitor.
        self._monitor = subprocess.Popen(
            [
                "swayidle", "-C", "/dev/null", "-w",
                "timeout", "1", "printf 'IDLE\\n'",
                "resume", "printf 'ACTIVE\\n'",
            ],
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._monitor_thread = threading.Thread(
            target=self._watch_activity, daemon=True
        )
        self._monitor_thread.start()

    def _watch_activity(self):
        try:
            for line in self._monitor.stdout:
                with self._lock:
                    self._idle = line.strip() == "IDLE"
                    if not self._idle:
                        self._cancel_off("keyboard or mouse activity")
        finally:
            with self._lock:
                self._idle = False
                self._cancel_off("activity monitor stopped")
                if not self._closed:
                    logger.error("Activity monitor stopped; automatic screen-off disabled")

    def _cancel_off(self, reason):
        # Called with the lock held. Clear the timer identity as well as
        # cancelling it, so a callback already waiting for the lock is harmless.
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
            logger.info("Cancelled pending screen-off: %s", reason)

    def request_off(self):
        with self._lock:
            if self._closed:
                return
            if self._monitor is None or self._monitor.poll() is not None:
                logger.warning("Ignoring OFF: activity monitor is unavailable")
                return
            # Swayidle's first idle notification arrives after one quiet second.
            # Continuous activity (including at startup) must also veto OFF.
            if not self._idle:
                logger.info("Ignoring OFF: keyboard or mouse is active")
                return
            if self._timer is not None:
                return

            timer = threading.Timer(
                SCREEN_OFF_DELAY_SECONDS, lambda: self._finish_off(timer)
            )
            timer.daemon = True
            self._timer = timer
            timer.start()
            logger.info("Screen-off pending in %s seconds", SCREEN_OFF_DELAY_SECONDS)

    def _finish_off(self, timer):
        with self._lock:
            if self._timer is not timer or self._closed:
                return
            self._timer = None
            if self._idle and self._monitor.poll() is None:
                set_screen_power(False)

    def request_on(self):
        with self._lock:
            if self._closed:
                return
            self._cancel_off("MQTT ON")
            set_screen_power(True)

    def close(self):
        with self._lock:
            self._closed = True
            self._cancel_off("shutdown")
        if self._monitor is not None:
            if self._monitor.poll() is None:
                self._monitor.terminate()
            try:
                self._monitor.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._monitor.kill()
                self._monitor.wait()
            if self._monitor_thread is not None:
                self._monitor_thread.join(timeout=5)
            self._monitor.stdout.close()


def set_screen_power(enabled):
    state = "on" if enabled else "off"

    try:
        subprocess.run(
            ["swaymsg", f'output {SWAY_OUTPUT} power {state}'],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )

        logger.info("Screen power: %s", state.upper())

    except subprocess.CalledProcessError as error:
        logger.error("Sway command failed: %s", error.stderr)

    except (OSError, subprocess.TimeoutExpired) as error:
        logger.error("Sway command failed: %s", error)


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0:
        logger.info("Connected to MQTT broker")
        client.subscribe(MQTT_TOPIC, qos=1)
    else:
        logger.error("Connection failed: %s", reason_code)


def on_message(client, userdata, message):
    if message.retain:
        logger.info("Ignoring retained command")
        return

    payload = message.payload.decode(errors="replace").strip().upper()

    logger.info("Received: %s", payload)

    if payload == "ON":
        userdata.request_on()

    elif payload == "OFF":
        userdata.request_off()

    else:
        logger.warning("Unknown command: %s", payload)


def main():
    controller = ScreenPowerController()
    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    else:
        client = mqtt.Client()

    client.on_connect = on_connect
    client.on_message = on_message
    client.user_data_set(controller)

    client.reconnect_delay_set(min_delay=1, max_delay=30)

    try:
        controller.start()
        client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
        client.loop_forever(retry_first_connection=True)
    except KeyboardInterrupt:
        pass
    except OSError as error:
        logger.error("Screen control failed: %s", error)
    finally:
        controller.close()
        client.disconnect()


if __name__ == "__main__":
    main()

