"""Command line entry point and application lifecycle."""

import argparse
import logging
import signal
import threading
from importlib.metadata import version
from pathlib import Path

from simple_python_app.generic_application import GenericApplication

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


class CommandLineParser(argparse.ArgumentParser):
    """Adapt GenericApplication's standard options to the service."""

    def add_argument(self, *flags, **kwargs):
        if "--logging-config" in flags or "--logging-dir" in flags:
            # The service only logs to stderr.
            return
        if "--quiet" in flags:
            kwargs["help"] = "Log warnings and errors only."
        elif "--verbose" in flags:
            kwargs["help"] = "Enable debug logging."
        elif "--config" in flags:
            kwargs.update(
                type=Path,
                metavar="PATH",
                help=(
                    "TOML configuration file (default: mqtt-screen-control/config.toml "
                    "under the XDG config directory)"
                ),
            )
        return super().add_argument(*flags, **kwargs)

    def parse_known_args(self, args=None, namespace=None):
        try:
            options, extra = super().parse_known_args(args, namespace)
            # GenericApplication otherwise discards unknown options, which
            # could silently select the default config after a typo.
            if extra:
                raise argparse.ArgumentError(None, "Unexpected arguments. See --help.")
            if options.verbose and options.quiet:
                raise argparse.ArgumentError(None, "--verbose and --quiet conflict")
            return options, []
        except argparse.ArgumentError as error:
            # The framework's argument error handler initializes file logging,
            # even when disabled. Report usage errors through run() instead.
            return argparse.Namespace(quiet=True, verbose=False, error=str(error)), []


class Application(GenericApplication):
    def __init__(self) -> None:
        name = "mqtt-screen-control"
        super().__init__(
            application_name=name,
            version=f"{name} {version(name)}",
            # Use XDG TOML settings and stderr even in a read-only working directory.
            application_config_init_enabled=False,
            logging_init_custom_logging_enabled=False,
            logging_init_default_logging_enabled=False,
        )
        self._arg_parser = CommandLineParser(
            prog=name,
            description="Control Sway output power via MQTT.",
            add_help=False,
            exit_on_error=False,
            allow_abbrev=False,
        )

    def run(self, args: argparse.Namespace) -> int:
        if hasattr(args, "error"):
            self.logm.error("%s", args.error)
            return 2
        level = logging.INFO
        if args.verbose:
            level = logging.DEBUG
        elif args.quiet:
            level = logging.WARNING
        logging.basicConfig(
            level=level, format="%(asctime)s [%(levelname)s] %(message)s"
        )
        path = args.config if args.config is not None else default_config_path()
        try:
            config = load_config(path)
        except ConfigError as error:
            self.logm.error("%s", error)
            return 2
        return run(config)


def main(argv: list[str] | None = None) -> int:
    return Application().start(argv)
