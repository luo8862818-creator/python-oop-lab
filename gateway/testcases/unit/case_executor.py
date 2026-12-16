import pytest

from gateway.mqtt.executor import TransportError
from conftest import BAD, FakeClient


def test_subscription_required(executor, client):
    executor.connect()
    with pytest.raises(TransportError, match="订阅"):
        executor.publish("down", {}, response_topic="up", match={}, timeout=1)
    assert not client.sent
    executor.subscribe("up")
    assert executor.ready == {"up"}


@pytest.mark.parametrize("stage,code", [("conn", BAD), ("conn", None), ("sub", BAD), ("sub", None)])
def test_no_publish_when_not_ready(executor, client, stage, code):
    setattr(client, stage, code)
    with pytest.raises(TransportError, match="CONNACK|SUBACK"):
        executor.connect()
        executor.subscribe("up")
    assert not client.sent and not executor.ready


def test_wrong_suback_mid(executor, client):
    executor.connect()
    client.sub = None
    client.queue.append(lambda: client.on_subscribe(client, None, 8, [client.conn], None))
    with pytest.raises(TransportError, match="SUBACK"):
        executor.subscribe("up")


def test_submission_rejected(client, send):
    client.rc = 4
    task = send()
    assert not task.submitted and task.status == "ERROR"


def test_ack_is_not_business_success(ready, send):
    task = send()
    assert task.submitted and task.publish_state == "PENDING"
    assert ready.wait_response(task) is None
    assert task.status == "TIMEOUT" and task.publish_state == "ACKED"


def test_no_ack(client, ready, send):
    client.ack = False
    task = send(timeout=15)
    client.receive({"taskId": "a"})
    ready.wait_response(task)
    assert task.final and task.publish_state == "TIMEOUT" and task.status == "ERROR"


def test_qos_zero(ready, send, client):
    ready.settings["qos"] = 0
    task = send()
    assert task.publish_state == "SENT"
    client.receive({"taskId": "a"})
    ready.wait_response(task)
    assert task.status == "RECEIVED"


def test_independent_deadlines(ready, send, client):
    short, long = send("a", 1), send("b", 3)
    ready.wait_response(long)
    assert (short.elapsed, long.elapsed) == (1, 3)
    assert short.status == long.status == "TIMEOUT"


def test_reconnect_only_restores_subscriptions(ready, send, client):
    task = send()
    client.queue.append(lambda: 7)
    ready.wait_response(task)
    assert task.status == "ERROR" and client.sent
    new = FakeClient()
    ready.factory = lambda _: new
    ready.connect()
    assert client.closed and new.subs == ["up"] and not new.sent


@pytest.mark.parametrize("wire", [b"\xffbad-json", '{"mac":"??"}', {"mac": None}])
def test_no_payload_repair(ready, client, wire):
    ready.publish("down", wire, response_topic="up", match={}, timeout=2)
    assert client.sent[0][1] == ('{"mac": null}' if isinstance(wire, dict) else wire)


def test_paho_factory_offline(settings):
    from bedband.mqtt.mqtt_client import make_client
    assert make_client(settings).connect_timeout == settings["connect_timeout_seconds"]
