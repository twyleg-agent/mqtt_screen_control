"""Command line entry point and application lifecycle."""

import argparse
import logging
import signal
import threading
from importlib.metadata import version
from pathlib import Path

from .config import Config, ConfigError, default_config_path, load_config
from .screen import ScreenPowerController, SwayError, check_sway

logger = logging.getLogger(__name__)


def run(config: Config) -> int:
    from .broker import create_client

    failed = threading.Event()
    stopping = False

    def report_failure(message: str) -> None:
        if not stopping:
            logger.error("%s", message)
            failed.set()

    def stop(signum, frame) -> None:
        # A signal can interrupt the main thread while it holds a lock.
        nonlocal stopping
        stopping = True

    controller = ScreenPowerController(config.screen, report_failure)
    client = create_client(config.mqtt, controller, report_failure)

    previous_sigint = signal.signal(signal.SIGINT, stop)
    previous_sigterm = signal.signal(signal.SIGTERM, stop)
    try:
        try:
            check_sway()
            if not stopping:
                controller.start()
            if not stopping and not failed.is_set():
                client.connect_async(config.mqtt.host, config.mqtt.port, keepalive=60)
                if client.loop_start() != 0:
                    report_failure("Could not start the MQTT network loop")
            while not stopping and not failed.wait(timeout=0.25):
                pass
        except SwayError as error:
            report_failure(str(error))
        except (OSError, RuntimeError, ValueError):
            report_failure("Could not start screen control")
        finally:
            try:
                controller.close()
            finally:
                try:
                    client.disconnect()
                finally:
                    client.loop_stop()
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm)
        signal.signal(signal.SIGINT, previous_sigint)
    return int(failed.is_set() and not stopping)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Control Sway output power via MQTT.")
    parser.add_argument(
        "--config",
        type=Path,
        help="TOML configuration path (default: mqtt-screen-control/config.toml under the XDG config directory)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version="%(prog)s " + version("mqtt-screen-control"),
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
    )
    path = args.config if args.config is not None else default_config_path()
    try:
        return run(load_config(path))
    except ConfigError as error:
        logger.error("%s", error)
        return 2
