"""Connect to MQTT and dispatch validated commands to the screen controller."""

import logging
from collections.abc import Callable

import paho.mqtt.client as mqtt

from .config import MqttConfig
from .screen import ScreenPowerController

logger = logging.getLogger(__name__)


def create_client(
    config: MqttConfig,
    controller: ScreenPowerController,
    on_failure: Callable[[str], None],
) -> mqtt.Client:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311)
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            if reason_code == "Server unavailable":
                logger.warning("MQTT broker is unavailable. Will retry.")
            else:
                on_failure(f"MQTT broker rejected the connection: {reason_code}")
            return
        logger.info("Connected to MQTT broker")
        result, _ = client.subscribe(config.topic, qos=1)
        if result == mqtt.MQTT_ERR_NO_CONN:
            logger.warning("Disconnected before subscribing. Will retry on reconnect.")
        elif result != mqtt.MQTT_ERR_SUCCESS:
            on_failure("Could not subscribe to the configured MQTT topic")

    def on_connect_fail(client, userdata):
        logger.warning("Could not reach MQTT broker. Will retry.")

    def on_subscribe(client, userdata, mid, reason_codes, properties):
        if len(reason_codes) != 1 or reason_codes[0] != 1:
            on_failure("MQTT broker did not grant the requested QoS 1 subscription")

    def on_message(client, userdata, message):
        if message.retain:
            logger.info("Ignoring retained MQTT command")
            return
        command = message.payload.strip().upper()
        if command == b"ON":
            controller.request_on()
        elif command == b"OFF":
            controller.request_off()
        else:
            logger.warning("Ignoring invalid MQTT command")

    client.on_connect = on_connect
    client.on_connect_fail = on_connect_fail
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    return client
