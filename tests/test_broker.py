from types import SimpleNamespace
from unittest.mock import Mock, call

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from mqtt_screen_control.broker import create_client
from mqtt_screen_control.config import MqttConfig


@pytest.fixture
def broker():
    controller = Mock()
    failure = Mock()
    client = create_client(
        MqttConfig("localhost", 1883, "desktop/one"), controller, failure
    )
    return client, controller, failure


def test_subscribes_at_qos_one_on_each_connect(broker):
    client, _, failure = broker
    wire = Mock()
    wire.subscribe.return_value = (mqtt.MQTT_ERR_SUCCESS, 1)
    client.on_connect(
        wire, None, None, ReasonCode(PacketTypes.CONNACK, "Server unavailable"), None
    )
    wire.subscribe.assert_not_called()
    for _ in range(2):
        client.on_connect(wire, None, None, ReasonCode(PacketTypes.CONNACK), None)
    assert wire.subscribe.call_args_list == [call("desktop/one", qos=1)] * 2
    assert client.callback_api_version is mqtt.CallbackAPIVersion.VERSION2
    failure.assert_not_called()


def test_permanent_connection_refusal_is_fatal(broker):
    client, _, failure = broker
    wire = Mock()
    client.on_connect(
        wire, None, None, ReasonCode(PacketTypes.CONNACK, "Not authorized"), None
    )
    wire.subscribe.assert_not_called()
    failure.assert_called_once_with(
        "MQTT broker rejected the connection: Not authorized"
    )


def test_subscribe_errors(broker):
    client, _, failure = broker
    wire = Mock()
    wire.subscribe.return_value = (mqtt.MQTT_ERR_NO_CONN, None)
    client.on_connect(wire, None, None, ReasonCode(PacketTypes.CONNACK), None)
    client.on_subscribe(
        wire, None, 1, [ReasonCode(PacketTypes.SUBACK, "Granted QoS 1")], None
    )
    failure.assert_not_called()
    wire.subscribe.return_value = (mqtt.MQTT_ERR_INVAL, None)
    client.on_connect(wire, None, None, ReasonCode(PacketTypes.CONNACK), None)
    client.on_subscribe(
        wire, None, 2, [ReasonCode(PacketTypes.SUBACK, "Unspecified error")], None
    )
    assert failure.call_count == 2


def test_dispatches_only_valid_nonretained_commands(broker, caplog):
    client, controller, failure = broker
    for payload, retained in [
        (b"\t on \n", False),
        (b"oFf", False),
        (b"OFF", True),
        (b"ON", True),
        (b"\xff", False),
        (b"private-value", False),
        (b"", False),
    ]:
        client.on_message(
            client, None, SimpleNamespace(retain=retained, payload=payload)
        )
    assert controller.mock_calls == [call.request_on(), call.request_off()]
    failure.assert_not_called()
    assert "private-value" not in caplog.text
