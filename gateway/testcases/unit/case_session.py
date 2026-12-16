"""全部使用注入的内存客户端，真实 Paho 不会被创建。"""
from threading import Event
from time import monotonic
from uuid import uuid4

import pytest

from conftest import FakeClient, BAD
from gateway.console import Console, emit
from gateway.mqtt.executor import TransportError
from gateway.mqtt.session import MqttSession
from gateway.protocol.config import run_get


@pytest.fixture(scope="session")
def shared_gateway():
    client = FakeClient()
    connections = []
    settings = dict(host="offline", port=1883, keepalive=60, qos=1,
                    connect_timeout_seconds=1, subscribe_timeout_seconds=1, publish_timeout_seconds=1)
    session = MqttSession(settings, factory=lambda _: connections.append(client) or client)
    client.reply = lambda req: client.receive(dict(req, result=1), client.subs[0])
    try:
        yield session, client, connections
    finally:
        session.close()
        assert client.closed


@pytest.mark.parametrize("case_id", ["GET-001", "GET-002"])
def test_multiple_pytest_cases_reuse_one_connection(shared_gateway, case_id):
    session, client, connections = shared_gateway
    mark = session.mark()
    result = run_get(session, "4851FFFFFF01", 2, shared=True)
    assert result["status"] == "PASS", case_id
    assert len(connections) == len(client.subs) == 1 and not client.closed
    records = session.records(mark)
    assert len(records.events) == len(records.tasks) == 1
    assert records.tasks[0].final["taskId"] == result["request"]["payload"]["taskId"]


@pytest.fixture
def live_loop(settings):
    client = FakeClient()
    session = MqttSession(settings, factory=lambda _: client)
    session.connect()
    session.subscribe("up")
    try:
        yield session, client
    finally:
        session.close()
        assert client.closed and not session.wait_ready(0)


def submit(session, key="A", timeout=2):
    return session.publish("down", {"taskId": key}, response_topic="up", match={"taskId": key},
                           timeout=timeout, final_match={"msgType": "result"})


def test_background_progress_before_wait(live_loop):
    session, client = live_loop
    task = submit(session)
    processed = Event()
    client.receive(dict(taskId="A", msgType="progress", transferPercent="30%"))
    client.queue.append(processed.set)
    # 测试线程没有调用 MQTT 的 wait 或 loop，监听线程仍须独立采集。
    assert processed.wait(2)
    assert len(task.responses) == 1
    assert session.wait_progress(task, "transferPercent", "30%", 1)["taskId"] == "A"
    assert session.wait_progress(task, "transferPercent", "40%", 0.03) is None
    assert task.status == "WAITING"
    client.receive(dict(taskId="A", msgType="result", result="1", transferPercent="100%"))
    assert session.wait_response(task)["result"] == "1"
    assert session.wait_progress(task, "transferPercent", "100%", 1) is None


def test_multiple_tasks_and_idle_timeout(live_loop):
    session, client = live_loop
    first, second = submit(session, timeout=0.08), submit(session, "B")
    client.receive(dict(taskId="B", msgType="progress", transferPercent="30%"))
    assert session.wait_progress(first, "transferPercent", "30%", 1) is None
    assert first.status == "TIMEOUT"
    assert session.wait_progress(second, "transferPercent", "30%", 1)
    assert not client.closed


def test_reconnect_does_not_republish_even_without_ack(settings):
    old, refused, fresh = FakeClient(), FakeClient(), FakeClient()
    old.ack = False
    refused.conn = BAD
    clients = iter([old, refused, fresh])
    session = MqttSession(settings, factory=lambda _: next(clients), retry_delay=0.04)
    try:
        session.connect()
        session.subscribe("up")
        session.subscribe("another")
        task = submit(session)
        old.queue.append(lambda: 7)
        assert session.wait_response(task) is None and task.status == "ERROR"
        assert task.submitted and task.published_at is None
        assert session.wait_ready(2)
        assert old.closed and refused.closed and sorted(fresh.subs) == ["another", "up"]
        assert len(old.sent) == 1 and not refused.sent and not fresh.sent
        new = submit(session, "new")
        fresh.receive(dict(taskId="A", msgType="result", result="1"))
        fresh.receive(dict(taskId="new", msgType="result", result="1"))
        assert session.wait_response(new)["taskId"] == "new"
        assert len(fresh.sent) == 1 and task.final is None
        assert session.records((0, 0)).events[0]["kind"] == "LATE"
    finally:
        session.close()


def test_close_interrupts_backoff(settings):
    client = FakeClient()
    session = MqttSession(settings, factory=lambda _: client, retry_delay=20)
    session.connect()
    session.subscribe("up")
    task = submit(session)
    client.queue.append(lambda: client.on_disconnect(client, None, None, None, None))
    assert session.wait_response(task) is None
    try:
        with pytest.raises(TransportError):
            submit(session, "other")
    finally:
        session.close()
    assert client.closed and len(client.sent) == 1


def test_offline_progress_demo(settings, monkeypatch):
    lines = []

    def record(line):
        lines.append(line)
        emit(line)

    monkeypatch.setattr("gateway.console.emit", record)
    console = Console()
    client = FakeClient()
    session = MqttSession(settings, factory=lambda _: client, notify=console)
    key = str(uuid4())
    identity = dict(taskId=key, usbmac="4851FFFFFF01", mac="C4D10600002C", target="SM02")
    start = monotonic()
    try:
        session.connect()
        session.subscribe("VS/UPLINK/GE/CONFIG/RSP/4851FFFFFF01")
        topic = "VS/UPLINK/GE/OTA/RSP/4851FFFFFF01"
        session.subscribe(topic)
        console.case("OTA-003", "SM02 正常固件升级（离线模拟）", identity["mac"], 3)
        task = session.publish("VS/DOWNLINK/GE/OTA/4851FFFFFF01", identity,
                               response_topic=topic, match=identity,
                               timeout=3, final_match={"msgType": "result"})
        for percent in range(10, 101, 10):
            client.receive(dict(identity, msgType="progress", downloadPercent=f"{percent}%"), topic)
        assert session.wait_progress(task, "downloadPercent", "100%", 2, where={"msgType": "progress"})
        assert task.final is None
        for percent in range(10, 101, 10):
            client.receive(dict(identity, msgType="progress", downloadPercent="100%",
                                transferPercent=f"{percent}%"), topic)
        assert session.wait_progress(task, "transferPercent", "100%", 2)
        assert task.final is None
        client.receive(dict(identity, msgType="result", result="1",
                            downloadPercent="100%", transferPercent="100%"), topic)
        result = session.wait_response(task)
        assert result["result"] == "1" and len(task.responses) == 21
        for field, value in identity.items():
            assert result[field] == value
            record(f"✓ {field} 一致")
        for field, title in (("downloadPercent", "下载"), ("transferPercent", "传输")):
            values = [e["payload"][field] for e in task.responses[:-1] if field in e["payload"]
                      and ("transferPercent" in e["payload"]) == (field == "transferPercent")]
            assert values == [f"{n}%" for n in range(10, 101, 10)]
            record(f"✓ {title}进度符合模拟预期")
        record(f"✓ 最终升级响应成功（模拟）\n测试结果：PASSED\n测试耗时：{monotonic() - start:.2f} 秒")
    finally:
        session.close()
    output = "\n".join(lines)
    assert output.count("固件下载") == output.count("固件传输") == 10
    assert output.index("传输完成") < output.index("收到最终响应") < output.index("PASSED")
