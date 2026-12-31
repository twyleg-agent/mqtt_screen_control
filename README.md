# mqtt_screen_control

MQTT-based screen power control for Sway on Linux. Run it as your normal user
inside a Sway/Wayland session with `swaymsg` and `swayidle` on your `PATH`.
The application requires Python 3.11 or newer. It uses
[simple_python_app](https://github.com/twyleg/simple_python_app) for CLI
parsing and startup, and Paho MQTT 2.x (`>=2.0,<3`) for broker communication.
CI covers Python 3.11 through 3.14 and tests both Paho 2.0.0
and the current 2.x release.

## Install

Install from a GitHub release tag with pipx:

```sh
pipx install 'git+https://github.com/twyleg-agent/mqtt_screen_control.git@v0.1.0'
mqtt-screen-control --help
mqtt-screen-control --version
```

You can replace `v0.1.0` with a commit SHA, or use `python -m pip install`
with the same URL inside a virtual environment. GitHub Releases also provides
versioned wheel and source archives.

## Configure and run

Save the [example configuration](examples/config.toml) to
`$XDG_CONFIG_HOME/mqtt-screen-control/config.toml`, or to
`~/.config/mqtt-screen-control/config.toml` when `XDG_CONFIG_HOME` is unset,
empty, or relative. Set the MQTT host and topic for your setup.

```toml
[mqtt]
host = "mqtt.example.invalid"
port = 1883
topic = "desktop/example/screen/control"

[screen]
output = "*"
off_delay_seconds = 10
```

| Setting | Meaning |
| --- | --- |
| `mqtt.host` | Required broker hostname or IP address. |
| `mqtt.port` | TCP port from 1 to 65535. Defaults to 1883. |
| `mqtt.topic` | Required topic for one desktop. Use an exact topic without wildcards. |
| `screen.output` | Sway output name (for example `DP-1`), a make/model/serial identifier, or `*` for all outputs. Defaults to `*`. |
| `screen.off_delay_seconds` | Positive delay in seconds, up to Python's platform timer limit. Fractions are allowed. Defaults to 10. |

This client connects using plain MQTT over TCP. Use a broker and network where
access to the screen-control topic is restricted to trusted publishers.

Start it manually in a Sway terminal:

```sh
mqtt-screen-control
mqtt-screen-control --config /path/to/config.toml
```

Use `-c` as a shorthand for `--config`. Logs go to stderr. Use `--quiet` for
warnings and errors or `--verbose` for debug logging.

The client uses MQTT 3.1.1 and subscribes at QoS 1 on each connection. It retries
when the broker is unavailable and exits if the broker refuses access or does
not grant the QoS 1 subscription. Send `ON` to power on the
selected outputs or `OFF` to request delayed power-off. Commands are
case-insensitive and accept surrounding ASCII whitespace. The client ignores
invalid payloads and messages marked as retained. Publish commands without the
retain flag.

`swayidle` must report at least one quiet second before the app will accept an
`OFF` request. The configured delay starts when an eligible `OFF` arrives.
Activity or `ON` cancels a pending `OFF`. Power-off requires the session to
remain idle and the monitor to be running at the end of the delay. If the
monitor stops, the app cancels pending power-off and exits with an error.
Ctrl+C and SIGTERM stop the app and clean up the MQTT client and monitor.

## Development

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
tox
python -m pytest
```

`tox` runs the Paho compatibility tests, formatting check, package build, and
CLI smoke checks. Unit tests use fakes for the broker, Sway, and timers. Use a
real Sway session and a broker to verify output selection and seat notifications
end to end.

## Builds and releases

Run `python -m build` in the development environment to generate the wheel
and source archive under `dist/`. The GitHub Actions release workflow runs
the test and build jobs when a `v*` tag is pushed. It checks that the tag
matches the version in `pyproject.toml`, then attaches both artifacts to the
GitHub release.

For the initial release, the owner can tag the merged commit `v0.1.0`.
For later releases, update `project.version` before tagging the merged commit
with the matching `v<version>` tag. The upstream artifacts are published on
GitHub Releases for use by downstream packaging.
