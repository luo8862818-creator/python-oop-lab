"""V1.6 OTA 反例与实机开关。全部是本地数据，不初始化真实客户端。"""
from copy import deepcopy

import pytest

from gateway.protocol.ota import inspect_messages, prepare, scenarios, select_live
from gateway.report.report_generator import redact
from gateway.ota_runner import run_ota
from gateway.mqtt.session import MqttSession

ROWS = scenarios()


def test_repeat_ge_quiet_window(settings, client, monkeypatch):
    """用模拟时钟重放失败终报后 15、20、25 秒继续传输的情况。"""
    session = MqttSession(settings, factory=lambda _: client, clock=lambda: client.now)
    commands = prepare(ROWS["OTA-005"])
    engine = session.engine
    engine.connect()
    topic = commands[0]["request"]["response_topic"]
    engine.subscribe(topic)
    for cmd in commands:
        engine.publish(**cmd["request"], match=cmd["match"], timeout=600, final_match={"msgType": "result"})
        client.loop(0)
    first, second = engine.tasks
    base = dict(second.match, target="GE", mac=second.payload["device"][0]["mac"].lower(),
                downloadPercent="100%")
    def receive(at, **fields):
        client.now = at
        client.receive(dict(base, **fields), topic)
        client.loop(0)

    receive(0, msgType="result", result="0", transferPercent="0%")
    for at, value in [(15, "10%"), (20, "20%"), (25, "30%"), (30, "30%"), (35, "bad")]:
        receive(at, msgType="progress", transferPercent=value)
    receive(40, msgType="progress", transferPercent="40%", mac="112233445566")
    def advance(delay):
        assert delay == 45
        client.now += delay

    monkeypatch.setattr(session._changed, "wait", advance)
    reason = session.wait_repeat_pair((0, 0), first, second, 60)
    assert "60 秒无新进度" in reason and client.now == 85
    assert first.status == "UNVERIFIED" and first.final is None
    assert second.final["result"] == "0"


@pytest.mark.parametrize("compact", ["0", "1"])
@pytest.mark.parametrize("continued", [True, False])
def test_repeat_after_result(settings, client, monkeypatch, capsys, tmp_path, compact, continued):
    from gateway.console import Console
    from gateway.report.report_generator import write_report
    monkeypatch.setenv("GATEWAY_COMPACT", compact)
    row = ROWS["OTA-005"]
    commands = prepare(row)
    for cmd in commands:
        cmd["timeout"] = 2
    commands[0]["repeat_quiet_seconds"] = .3
    topic = commands[0]["request"]["response_topic"]

    def reply(req):
        base = dict(taskId=req["taskId"], usbmac=req["usbmac"], target="SM02",
                    mac=req["device"][0]["mac"], downloadPercent="100%")
        if len(client.sent) == 1:
            client.receive(dict(base, msgType="progress", transferPercent="30%"), topic)
            return
        final = dict(base, msgType="result", transferPercent="0%", result="0")
        client.receive(final, topic)
        client.receive(final, topic, retain=True)
        if continued:
            client.receive(dict(base, msgType="progress", transferPercent="60%"), topic)
        client.receive(final, topic)

    client.reply = reply
    session = MqttSession(settings, factory=lambda _: client, notify=Console(), wall=lambda: 1000.213)
    try:
        result = run_ota(session, row, commands)
        records = session.records((0, 0))
    finally:
        session.close()
    assert result["status"] == "UNVERIFIED" and result["elapsed"] < 1.5
    assert len(client.sent) == 2 and records.tasks[0].final is None
    assert records.tasks[1].final["result"] == "0"
    output = capsys.readouterr().out
    path = write_report("OTA-005", result, records, tmp_path)
    timeline = "\n".join(p.read_text(encoding="utf8") for p in (path / "allure-results").glob("*.txt"))
    assert "08:16:40:213" in output and "08:16:40.213" in timeline
    if continued:
        assert "再次返回" in result["reason"]
        for text in (timeline, output):
            assert "终报后继续上报" in text and "固件传输 60%" in text
            assert "终报后再次收到结果" in text
    else:
        assert "无新进度" in result["reason"]


@pytest.mark.parametrize("case,expected,hint", [
    ("OTA-003-ID", "UNVERIFIED", "缺少 taskId"),
    ("OTA-003", "UNVERIFIED", "失败终报"),
    ("OTA-002", "FAIL", "预期参数拒绝"),
    ("OTA-001", "TIMEOUT", "尚无传输进度"),
])
def test_field_replay(client, settings, case, expected, hint):
    row = ROWS[case]
    commands = prepare(row)
    if case == "OTA-002":
        commands = commands[-1:]
    for cmd in commands:
        cmd["timeout"] = .18

    def reply(req):
        data = dict(usbmac=req["usbmac"], target="SM02", msgType="progress", downloadPercent="100%")
        if case == "OTA-003":
            data = dict(usbmac=req["usbmac"], target="", msgType="result", result="0")
        elif "taskId" in req:
            data.update(taskId=req["taskId"])
        client.receive(data, commands[0]["request"]["response_topic"])

    client.reply = reply
    session = MqttSession(settings, factory=lambda _: client)
    try:
        result = run_ota(session, row, commands)
        assert result["status"] == expected and hint in result["reason"]
        assert len(client.sent) == 1
        assert session.engine.tasks[0].final is None
    finally:
        session.close()


def test_live_limits():
    local = dict(gateway={"usbmac": "4851ADFFFFFF"}, response_timeout_seconds=10, ota={
        "SM02": {"mac": "C4D106000001", "url": "https://example.org/test.bin"},
        "absent_mac": "C4D100000003", "absent_timeout_seconds": 120})
    for key, seconds in [("OTA-003-ID", 10), ("OTA-003", 10), ("OTA-002", 10),
                         ("OTA-001", 120), ("OTA-010", 600)]:
        assert all(c["timeout"] == seconds for c in prepare(ROWS[key], local))
    assert prepare(ROWS["OTA-005"], local)[0]["repeat_quiet_seconds"] == 60
    local["ota"]["repeat_quiet_seconds"] = 90
    assert prepare(ROWS["OTA-005"], local)[0]["repeat_quiet_seconds"] == 90


def test_live_download_only_without_mac(frames):
    cmd, data = frames
    del data[0]["mac"]
    assert inspect_messages(cmd, data) == "success"
    del data[1]["mac"]
    with pytest.raises(ValueError):
        inspect_messages(cmd, data)


def test_ota_console_wait(executor, client, capsys, monkeypatch):
    from gateway.console import Console
    monkeypatch.setenv("GATEWAY_COMPACT", "1")
    executor.notify = Console()
    executor.connect()
    cmd = prepare(ROWS["OTA-010"])[0]
    executor.subscribe(cmd["request"]["response_topic"])
    task = executor.publish(**cmd["request"], timeout=600, match=cmd["match"],
                            final_match={"msgType": "result"})
    client.receive(dict(task.match, target="SM02", msgType="progress", downloadPercent="100%"),
                   task.response_topic)
    executor.poll()
    executor.poll()
    client.now += 16
    executor.poll()
    executor.poll()
    output = capsys.readouterr().out
    assert "最多等待 600 秒" in output and "尚无传输进度" in output
    assert output.count("剩余约") == 1 and task.status == "WAITING"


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
