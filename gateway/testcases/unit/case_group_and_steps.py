"""多 MAC 报文路由与流程失败路径。"""
import json

import pytest

from gateway.mqtt.session import MqttSession
from gateway.protocol.ota import evaluate, prepare, scenarios
from gateway.workflow import Workflow, expand

ROW = scenarios()["OTA-012"]


def group(macs):
    config = dict(gateway={"usbmac": "4851FFFFFF01"},
                  ota={"SC02": dict(macs=macs, url="https://example.org/test.bin")})
    return prepare(ROW, config)[0]


@pytest.mark.parametrize("macs", [
    [], ["4852FF000035"], ["4852FF000035", "48:52:ff:00:00:35"],
    ["4852FF000035", "bad"], [f"48520000000{i}" for i in range(6)],
])
def test_group_preflight(macs):
    with pytest.raises(ValueError):
        group(macs)


def start(executor, cmd):
    executor.connect()
    executor.subscribe(cmd["request"]["response_topic"])
    return executor.publish(**cmd["request"], timeout=1, match=cmd["match"],
                            response_macs=cmd["response_macs"], final_match={"msgType": "result"})


def final(cmd, mac):
    return dict(cmd["match"], mac=mac, target="SC02", msgType="result",
                downloadPercent="100%", transferPercent="100%", result="1")


def test_five_devices_one_publish_reversed_duplicate_and_unknown(executor, client):
    macs = [f"48520000000{i}" for i in range(5)]
    cmd = group(macs)
    task = start(executor, cmd)
    topic = task.response_topic
    client.receive(final(cmd, "000000000000"), topic)
    client.receive(final(cmd, None), topic)
    client.receive(final(cmd, macs[-1]), topic)
    for mac in reversed(macs):
        client.receive(final(cmd, mac), topic)
    results = executor.wait_response(task)
    assert len(client.sent) == 1 and len(json.loads(client.sent[0][1])["device"]) == 5
    assert list(results) == macs
    assert [e["kind"] for e in executor.events[:4]] == ["UNMATCHED", "INVALID_FIELD", "MATCHED", "DUPLICATE"]
    assert len(task.responses) == 5
    assert evaluate(cmd, task)["status"] == "PASS"


def test_group_failure_does_not_overwrite_other_device(executor, client):
    cmd = prepare(ROW)[0]
    task = start(executor, cmd)
    a, b = cmd["response_macs"]
    client.receive(dict(final(cmd, a), result="0", transferPercent="20%"), task.response_topic)
    client.receive(final(cmd, b), task.response_topic)
    executor.wait_response(task)
    result = evaluate(cmd, task)
    assert result["status"] == "FAIL" and result["business"] == "MIXED"
    assert result["devices"][b]["status"] == "PASS" and a in result["reason"]


def test_conflicting_result_fails(executor, client):
    cmd = prepare(ROW)[0]
    task = start(executor, cmd)
    mac = cmd["response_macs"][0]
    client.receive(final(cmd, mac), task.response_topic)
    client.receive(dict(final(cmd, mac), result="0"), task.response_topic)
    assert executor.wait_response(task) is None
    assert task.status == "FAIL" and mac in task.reason


def test_group_rejected_without_mac(executor, client):
    cmd = prepare(ROW)[0]
    task = start(executor, cmd)
    client.receive(dict(cmd["match"], target="", msgType="result", result="0"), task.response_topic)
    executor.wait_response(task)
    assert evaluate(cmd, task)["status"] == "FAIL"


def test_expand_preserves_types():
    assert expand(["${x}", "v${x}", "${flag}"], {"x": 9, "flag": False}) == [9, "v9", False]
    with pytest.raises(ValueError):
        expand("${missing}", {})


@pytest.mark.parametrize("step,status", [
    ({"manual": {"prompt": "确认恢复"}}, "BLOCKED"),
    ({"extract": {"field": "missing.response", "as": "v"}}, "FAIL"),
    ({"assert": [{"field": "missing", "op": "==", "value": 1}]}, "FAIL"),
    ({"custom_script": "unknown"}, "FAIL"),
])
def test_failed_step_stops_subsequent_publish(step, status, client, settings):
    session = MqttSession(settings, factory=lambda _: client)
    flow = Workflow(session, simulate=lambda *_: None, manual=lambda _: False)
    try:
        result = flow.run(dict(name="失败退出", steps=[step, {"publish": {
            "template": "config_get", "as": "after", "mock": "success"}}]))
    finally:
        session.close()
    assert result["status"] == status and not client.sent
    assert len(result["steps"]) == 1 and result["steps"][0]["output"]["reason"]
