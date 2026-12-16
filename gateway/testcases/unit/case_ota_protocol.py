"""V1.6 OTA 反例与实机开关。全部是本地数据，不初始化真实客户端。"""
from copy import deepcopy

import pytest

from gateway.protocol.ota import inspect_messages, prepare, scenarios, select_live
from gateway.report.report_generator import redact
from gateway.ota_runner import run_ota
from gateway.mqtt.session import MqttSession

ROWS = scenarios()


@pytest.fixture
def frames():
    cmd = prepare(ROWS["OTA-010"])[0]
    request = cmd["request"]["payload"]
    base = dict(taskId=request["taskId"], usbmac=request["usbmac"],
                target="SM02", mac="c4:d1:06:00:00:2c")
    return cmd, [dict(base, msgType="progress", downloadPercent="50%"),
                 dict(base, msgType="progress", downloadPercent="100%", transferPercent="30%"),
                 dict(base, msgType="result", downloadPercent="100%", transferPercent="100%", result="1")]


@pytest.mark.parametrize("index,patch", [
    (0, {"downloadPercent": "10.0%"}), (0, {"downloadPercent": "15%"}),
    (0, {"downloadPercent": 10}), (0, {"downloadPercent": "110%"}),
    (0, {"downloadPercent": "10 %"}), (0, {"transferPercent": "0%"}),
    (0, {"result": "0"}), (0, {"msgType": "other"}),
    (1, {"transferPercent": "29%"}), (1, {"mac": "4852FF000035"}),
    (1, {"usbmac": "other"}), (1, {"taskId": "other"}), (1, {"target": "SC02"}),
    (2, {"result": 1}), (2, {"result": True}), (2, {"result": "2"}),
    (2, {"result": "0"}), (2, {"transferPercent": "90%"}), (2, {"target": ""}),
])
def test_bad_message(frames, index, patch):
    command, messages = frames
    messages[index].update(patch)
    with pytest.raises(ValueError):
        inspect_messages(command, messages)


@pytest.mark.parametrize("key", ["transferPercent", "result", "downloadPercent", "mac", "target"])
def test_missing_final_fields(frames, key):
    command, messages = frames
    del messages[-1][key]
    with pytest.raises(ValueError):
        inspect_messages(command, messages)


def test_failure_keeps_progress(frames):
    cmd, data = frames
    data[-1].update(result="0", transferPercent="30%")
    assert inspect_messages(cmd, data) == "transfer_failure"
    data[-1].pop("transferPercent")
    data[-1]["downloadPercent"] = "50%"
    assert inspect_messages(cmd, [data[0], data[-1]]) == "download_failure"
    data[-1]["downloadPercent"] = "40%"
    with pytest.raises(ValueError):
        inspect_messages(cmd, [data[0], data[-1]])


def test_download_and_transfer_complete_without_result(client, settings, frames):
    cmd, data = frames
    cmd["timeout"] = 0.16
    data[1]["transferPercent"] = "100%"
    client.reply = lambda _: client.receive(data[1], cmd["request"]["response_topic"])
    session = MqttSession(settings, factory=lambda _: client)
    try:
        assert run_ota(session, ROWS["OTA-010"], [cmd])["status"] == "TIMEOUT"
        assert len(client.sent) == 1
    finally:
        session.close()


def test_manual_cancel_stops_retry(client, settings):
    row = ROWS["OTA-008"]
    commands = prepare(row)
    commands[0]["timeout"] = 1
    def reply(req):
        client.receive(dict(taskId=req["taskId"], usbmac=req["usbmac"], target="SM02",
                            mac=req["device"][0]["mac"], msgType="progress",
                            downloadPercent="100%", transferPercent="30%"),
                       commands[0]["request"]["response_topic"])
    client.reply = reply
    session = MqttSession(settings, factory=lambda _: client)
    try:
        assert run_ota(session, row, commands, intervention=lambda _: False)["status"] == "BLOCKED"
        assert len(client.sent) == 1
    finally:
        session.close()


def test_disabled_by_default():
    assert select_live(False, ["OTA-010"]) is None
    assert select_live(True, ["OTA-010"]) == ROWS["OTA-010"]
    with pytest.raises(ValueError):
        select_live(True, ["OTA-010"], worker=True)


@pytest.mark.parametrize("ids", [None, [], ["all"], ["OTA-010", "OTA-007"], ["OTA-010", "OTA-010"]])
def test_live_requires_exactly_one_case(ids):
    with pytest.raises(ValueError):
        select_live(True, ids)


def test_live_uses_local_device_and_url():
    local = dict(gateway={"usbmac": "4851ADFFFFFF"}, ota={
        "SM02": {"mac": "C4D106000001", "url": "https://example.org/test.bin?signature=secret"}})
    row = deepcopy(ROWS["OTA-010"])
    req = prepare(row, local)[0]["request"]
    assert req["topic"].endswith(local["gateway"]["usbmac"])
    assert req["payload"]["device"] == [{"mac": "C4D106000001"}]
    assert req["payload"]["url"].endswith("secret") and "secret" not in str(redact(req))
    for change in ({"device": [{"mac": "C4D106000002"}]}, {"url": "https://example.org/other.bin"},
                   {"target": "GE"}, {"usbmac": "4851FFFFFF01"}):
        row["commands"][0]["override"] = change
        with pytest.raises(ValueError):
            prepare(row, local)


def test_yaml_requests():
    commands = prepare(ROWS["OTA-003"])
    for spec, command in zip(ROWS["OTA-003"]["commands"], commands):
        assert spec["delete"][0] not in command["request"]["payload"]
    assert "taskId" not in prepare(ROWS["OTA-003-ID"])[0]["request"]["payload"]
    assert [c["request"]["payload"]["device"][0]["mac"] for c in prepare(ROWS["OTA-002"])] == [
        "C4D1", "C4D10600002CFF", "C4D1060000ZZ"]
    invalid, valid = prepare(ROWS["OTA-007"])
    assert invalid["request"]["payload"]["url"] != valid["request"]["payload"]["url"]
    assert invalid["match"]["taskId"] != valid["match"]["taskId"]
