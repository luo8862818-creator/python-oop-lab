"""专项测试均使用内存客户端，不读取实机地址。"""
import json
from time import sleep

import pytest

from case_config_set import Device, MAC
from case_ota import stream
from gateway import special, special_config
from gateway.config_loader import ROOT
from gateway.config_set import CheckFailed
from gateway.mqtt.session import MqttSession
from gateway.report.report_generator import write_report
from gateway.special_ble import ADV, RSP, SYNC, WAVE, run_ble
from gateway.special_ota import run_upgrade

A, B, C = "C4D100000001", "C4D100000002", "485200000001"


@pytest.fixture
def cfg(settings):
    return dict(gateway=dict(mac=A, usbmac=MAC), mqtt=settings, response_timeout_seconds=1,
                ota=dict(absent_mac="C4D100000003", SM02=dict(mac=A, second_mac=B, url="http://lab/a.bin"),
                         SC02=dict(mac=C, url="http://lab/c.bin", macs=[])))


@pytest.fixture
def session(client, settings):
    s = MqttSession(settings, factory=lambda _: client)
    try:
        yield s
    finally:
        s.close()


def test_preflight(cfg, monkeypatch):
    assert len(special.CASES) == 29
    cfg["ota"]["SM02"]["second_mac"] = ""
    cfg["ota"]["absent_mac"] = ""
    blocked = []
    for k in special.CASES:
        try:
            special.plan(k, cfg)
        except ValueError:
            blocked.append(k)
    assert blocked == ["O02", "O03a", "O03b", "B02", "B06", "B07"]
    cfg["ota"]["absent_mac"] = A.lower()
    with pytest.raises(ValueError):
        special.plan("O03a", cfg)
    cfg["ota"]["SM02"]["second_mac"] = C
    with pytest.raises(ValueError):
        special.plan("O02", cfg)
    monkeypatch.setattr(special, "MqttSession", lambda *a, **kw: pytest.fail("未授权"))
    monkeypatch.setattr("builtins.input", lambda _: "YES")
    special.execute(special.plan("O09", cfg), cfg)
    monkeypatch.setattr("builtins.input", lambda _: "0")
    special.execute(special.plan("O01", cfg), cfg)


def report_offline(key, result, notes, session):
    data = dict(result, observations=notes, mode="OFFLINE", name=special.CASES[key])
    write_report(key, data, session.records((0, 0)), ROOT / "reports/special")


@pytest.mark.parametrize("key", [k for k in special.CASES if k.startswith("O")])
def test_ota(key, cfg, session, client, sample):
    p = special.plan(key, cfg)
    p["action"] = "bcgstop"
    topic = "VS/UPLINK/GE/OTA/RSP/" + MAC
    pending = []
    calls = []
    for cmd in p["cmds"]:
        cmd["timeout"] = 2

    def reply(wire):
        if wire.get("action") == "get":
            client.receive(dict(sample, **wire, result=1), "VS/UPLINK/GE/CONFIG/RSP/"+MAC)
            return
        i = len(calls)
        calls.append(wire)
        if "data" in wire:
            client.receive(dict(taskId=wire["taskId"], usbmac=MAC, mac=A, action="bcgstop", result=1), RSP+MAC)
            messages = []
        else:
            profile = p["cmds"][i]["mock"]
            if key == "O09":
                profile = "bad_request"
            if not i and key in ("O02", "O07", "O04", "O11"):
                profile = "pause"
            messages = stream(wire, profile, MAC)
            if profile == "pause":
                pending.append(dict(messages[-1], msgType="result", result="1", transferPercent="100%"))
            if profile == "interrupted":
                pending.append(messages.pop())
            if key == "O04" and not i:
                messages = messages[:3]
                pending.clear()
        if i == 1 and pending:
            messages.extend(pending)
            pending.clear()
        for msg in messages:
            client.receive(msg, topic)

    def confirm(_):
        if pending:
            client.receive(pending.pop(), topic)
        return True

    client.reply = reply
    notes = []
    out = run_upgrade(session, p, notes, confirm)
    report_offline(key, out, notes, session)
    assert out["status"] == ("UNVERIFIED" if key in ("O01", "O07", "O08", "O09", "O10", "O11", "O04")
                              else "PASS"), out
    assert len(calls) == len(p["cmds"]) + (key == "O07")
    if key == "O02":
        assert [c["device"][0]["mac"] for c in calls] == [A, B]
        assert calls[0]["url"] == calls[1]["url"]
    if key == "O10":
        assert calls[-2]["device"] == [{}] and "taskId" not in calls[-1]
    if key == "O09":
        assert calls[0]["target"] == "SM02" and calls[0]["url"].endswith("c.bin")
    if key == "O13":
        assert len(calls) == 4


@pytest.mark.parametrize("key", [k for k in special.CASES if k.startswith("C")])
def test_settings(key, cfg, session, client, sample, monkeypatch, tmp_path):
    dev = Device(client, sample)
    state = dict(dev.state)
    monkeypatch.setattr(special_config, "save_backup", lambda *a: tmp_path)
    monkeypatch.setattr(session, "observe", lambda *a: [
        dict(retained=False, dup=False, arrival=t, payload=dict(usbmac=MAC, device=[{"rssi": "-70"}]))
        for t in (2, 5)])
    if key in special_config.PERIOD:
        original = dev.reply

        def reply(wire):
            if "scan_report_time" in wire:
                value = wire["scan_report_time"]
                dev.state["scan_report_time"] = value
                client.receive(dict(usbmac=MAC, action="set", result=1, taskId=wire["taskId"]),
                               "VS/UPLINK/GE/CONFIG/RSP/"+MAC)
            else:
                original(wire)
        client.reply = reply
    notes = []
    out = special_config.run_config(session, special.plan(key, cfg), notes, lambda _: True)
    report_offline(key, out, notes, session)
    assert out["status"] == ("PASS" if key in ("C05", "C06", "C07") else "UNVERIFIED"), out
    assert out["restore"] == "VERIFIED" and dev.state == state
    if key == "C06":
        assert dev.writes == 4
        assert notes[0]["response_order"] == [1, 2, 3] and not notes[0]["missing"]
    if key in ("C04", "C08"):
        assert not dev.writes
    if key in special_config.PERIOD:
        assert json.loads(client.sent[1][1])["scan_report_time"] == special_config.PERIOD[key]


@pytest.mark.parametrize("key", [k for k in special.CASES if k.startswith("B")])
def test_bedband(key, cfg, session, client, monkeypatch):
    if key == "B04":
        cfg["sleep_lookback_seconds"] = 300
    p = special.plan(key, cfg)
    notes, pending, calls = [], [], []
    if "rules" in p:
        p["rules"]["capture"]["sleep_sync_timeout_seconds"] = 2

    def reply(wire):
        if wire.get("action") == "get":
            client.receive(dict(wire, result=1, scan_report_time=3), "VS/UPLINK/GE/CONFIG/RSP/" + MAC)
            return
        calls.append(wire)
        data = wire["data"]
        mac = data["mac"]
        base = dict(usbmac=MAC, mac=mac, taskId=wire["taskId"])
        if data["action"] != "datasync":
            client.receive(dict(base, action=data["action"], result=int(mac in (A, B))), RSP+MAC)
            client.receive(dict(device=[dict(mac=mac, data="aa")]), WAVE+MAC)
        else:
            for n in (1, 2):
                frames = (["e3051166200000"] if n == 1 else [])
                frames.append(f"e320116b40{n-1:04x}" + "00"*27)
                if n == 2:
                    frames.append("e305116c500002")
                packet = dict(base, connResult=1, pkgSeq=n, isEnd=n==2, dataType="syncData",
                              syncResult="complete" if n==2 else "normal",
                              syncDataCnt=len(frames), syncData=frames)
                if n == 2 and len(calls) == 1 and key != "B06":
                    pending.append(packet)
                else:
                    client.receive(packet, SYNC+MAC)
        if len(calls) > 1 and pending:
            client.receive(pending.pop(), SYNC+MAC)

    def confirm(_):
        sleep(.006)
        if pending:
            client.receive(pending.pop(), SYNC+MAC)
        return True

    client.reply = reply
    monkeypatch.setattr(session, "observe", lambda *a: [
        dict(topic=ADV+MAC, retained=False, payload=dict(device=[dict(mac=A), dict(mac=B)]))])
    try:
        result = run_ble(session, p, notes, confirm)
    except CheckFailed as exc:
        result = dict(status=exc.status, reason=str(exc))
    report_offline(key, result, notes, session)
    assert result["status"] == "PASS", (notes, result)
    assert len(calls) == {"B01":12, "B03":4, "B06":4}.get(key, 2)
    if key == "B01":
        assert [n["stage"] for n in notes if n.get("wave")] == ["连续连接后", "重连后"]
    if key == "B03":
        assert [w["data"]["action"] for w in calls] == ["datasync", "bcgstop", "bcgstart", "datasync"]
    if key == "B04":
        assert calls[0]["data"] == calls[1]["data"] and calls[0]["taskId"] != calls[1]["taskId"]
        data = calls[0]["data"]
        assert data["end_timestamp"] - data["start_timestamp"] >= 300_000


def test_menu_preflight_and_cancel(cfg, monkeypatch, capsys):
    from gateway import menu
    answers = iter(["7", "4", "0", "7", "5", "3", "no", "0"])
    monkeypatch.setattr(special, "load_config", lambda: cfg)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(special, "MqttSession", lambda *a, **kw: pytest.fail("未经确认发起连接"))
    assert menu.run() == 0
    text = capsys.readouterr().out
    assert "参数就绪 29 项" in text and "O01 同一设备" in text


@pytest.mark.parametrize("fault,restore", [("", "VERIFIED"), ("restore_rejected", "FAILED")])
def test_power_cancel(cfg, session, client, sample, monkeypatch, tmp_path, fault, restore):
    dev = Device(client, sample)
    dev.fault = fault
    monkeypatch.setattr(special_config, "save_backup", lambda *a: tmp_path)
    result = special_config.run_config(session, special.plan("C07", cfg), [], lambda _: False)
    assert result["restore"] == restore and dev.writes == 2
    assert result["status"] == ("FAIL" if fault else "UNVERIFIED")


def test_no_broadcast_no_set(cfg, session, client, sample, monkeypatch, tmp_path):
    dev = Device(client, sample)
    monkeypatch.setattr(special_config, "save_backup", lambda *a: tmp_path)
    monkeypatch.setattr(session, "observe", lambda *a: [])
    result = special_config.run_config(session, special.plan("C01", cfg), [], lambda _: True)
    assert result["status"] == "BLOCKED" and dev.writes == 0


@pytest.mark.parametrize("key,expected", [("C01", "PASS"), ("C06", "FAIL")])
def test_broadcast_after_set(cfg, session, client, sample, monkeypatch, tmp_path, key, expected):
    dev = Device(client, sample)
    before = dev.state.copy()
    monkeypatch.setattr(special_config, "save_backup", lambda *a: tmp_path)
    event = dict(retained=False, dup=False, arrival=1, payload=dict(usbmac=MAC, device=[{"rssi": "-86"}]))
    monkeypatch.setattr(session, "observe", lambda *a: [event, dict(event, arrival=4)])
    result = special_config.run_config(session, special.plan(key, cfg), [], lambda _: True)
    assert result["status"] == expected and dev.state == before
    assert result["restore"] == "VERIFIED"


def test_o02_no_late_publish(cfg, session, client):
    def reply(wire):
        client.receive(stream(wire, "ok", MAC)[-1], "VS/UPLINK/GE/OTA/RSP/" + MAC)
    client.reply = reply
    result = run_upgrade(session, special.plan("O02", cfg), [], lambda _: True)
    assert result["status"] == "UNVERIFIED" and len(client.sent) == 1


@pytest.mark.parametrize("key", ["O01", "O02", "O07"])
@pytest.mark.parametrize("wrong", [{"target": "SC02"}, {"mac": B}])
def test_wrong_progress_stops_before_second_command(cfg, session, client, key, wrong):
    p = special.plan(key, cfg)
    p["action"] = "bcgstop"
    def reply(wire):
        msg = stream(wire, "pause", MAC)[-1]
        client.receive(dict(msg, **wrong), p["cmds"][0]["request"]["response_topic"])
        client.receive(dict(msg, msgType="result", result="0"), p["cmds"][0]["request"]["response_topic"])
    client.reply = reply
    result = run_upgrade(session, p, [], lambda _: True)
    assert result["status"] == "FAIL" and len(client.sent) == 1
    assert "终报 result=0" in result["reason"]


@pytest.mark.parametrize("key,count", [("O13", 4), ("O06", 2), ("O03a", 1)])
def test_short_failure(cfg, session, client, key, count):
    from gateway.protocol.ota import BAD_URL
    p = special.plan(key, cfg)
    def reply(wire):
        if wire["url"] == BAD_URL or key == "O03a":
            messages = [dict(taskId=wire["taskId"], usbmac=MAC, target="SM02", msgType="result", result="0")]
        else:
            messages = stream(wire, "ok", MAC)
        for msg in messages:
            client.receive(msg, p["cmds"][0]["request"]["response_topic"])
    client.reply = reply
    result = run_upgrade(session, p, [], lambda _: False)
    assert result["status"] == ("UNVERIFIED" if key == "O03a" else "PASS")
    assert len(client.sent) == count


def test_repeat_failure_before_quiet_timeout(cfg, session, client):
    p = special.plan("O01", cfg)
    p["cmds"][0]["repeat_quiet_seconds"] = .08
    def reply(wire):
        msg = stream(wire, "pause", MAC)[-1]
        if len(client.sent) == 2:
            msg.update(msgType="result", target="GE", result="0")
        client.receive(msg, p["cmds"][0]["request"]["response_topic"])
    client.reply = reply
    out = run_upgrade(session, p, [], lambda _: True)
    assert out["status"] == "FAIL" and "target" in out["reason"]


def test_o10_unattributed_requires_confirm(cfg, session, client):
    p = special.plan("O10", cfg)
    p["cmds"][0]["timeout"] = .12
    def reply(wire):
        data = stream(wire, "bad_request", MAC)[0]
        if len(client.sent) == 1:
            data.pop("taskId")
        client.receive(data, p["cmds"][0]["request"]["response_topic"])
    client.reply = reply
    out = run_upgrade(session, p, [], lambda _: True)
    assert len(client.sent) == 10 and out["attempts"][0]["confirmed"]
    assert out["status"] == "UNVERIFIED"


@pytest.mark.parametrize("mode,status", [("one", "BLOCKED"), ("silent", "TIMEOUT"), ("rejected", "FAIL")])
def test_sync_without_middle_packet(cfg, session, client, mode, status):
    p = special.plan("B04", cfg)
    p["rules"]["capture"]["sleep_sync_timeout_seconds"] = .2
    def reply(wire):
        packet = dict(taskId=wire["taskId"], mac=A, usbmac=MAC, connResult=0)
        if mode == "one":
            packet.update(connResult=1, dataType="syncData", isEnd=True, pkgSeq=1, syncResult="complete",
                          syncDataCnt=3, syncData=["e3051166200000", "e320116b400000"+"00"*27, "e305116c500001"])
        if mode != "silent":
            client.receive(packet, SYNC+MAC)
    client.reply = reply
    notes = []
    with pytest.raises(CheckFailed) as err:
        run_ble(session, p, notes, lambda _: sleep(.005) or True)
    assert err.value.status == status and len(client.sent) == 1
    if mode == "one":
        assert notes[-1]["status"] == "PASS" and "单包" in str(err.value)


@pytest.mark.parametrize("key,field", [("O02", "transferPercent"), ("O07", "transferPercent"),
                                        ("O04", "downloadPercent")])
def test_progress_can_skip_thirty(cfg, session, client, key, field):
    from gateway.ota_runner import IN_PROGRESS, trigger
    cmd = special.plan(key, cfg)["cmds"][0]
    request = cmd["request"]
    session.connect()
    session.subscribe(request["response_topic"])

    def reply(wire):
        msg = stream(wire, "pause", MAC)[-1]
        if field == "downloadPercent":
            msg.pop("transferPercent")
        msg[field] = "40%"
        client.receive(msg, request["response_topic"])

    client.reply = reply
    task = session.publish(**request, match=cmd["match"], timeout=1, final_match={"msgType": "result"})
    notes = []
    assert trigger(session, task, field, IN_PROGRESS, notes) is None
    assert notes[0]["value"] == "40%"


def test_insufficient_interval_blocks_write(cfg, session, client, sample, monkeypatch, tmp_path):
    dev = Device(client, sample)
    monkeypatch.setattr(special_config, "save_backup", lambda *a: tmp_path)
    monkeypatch.setattr(session, "observe", lambda *a: [
        dict(retained=False, dup=False, arrival=1, payload=dict(usbmac=MAC))])
    result = special_config.run_config(session, special.plan("C03", cfg), [], lambda _: True)
    assert result["status"] == "BLOCKED" and dev.writes == 0


def test_absent_device_progress_blocks_real_upgrade(cfg, session, client):
    p = special.plan("O03a", cfg)
    cmd = p["cmds"][0]

    def reply(wire):
        data = stream(wire, "offline_device", MAC)[-1]
        client.receive(dict(data, transferPercent="30%"), cmd["request"]["response_topic"])

    client.reply = reply
    out = run_upgrade(session, p, [], lambda _: True)
    assert out["status"] == "FAIL" and "实际传输" in out["reason"]
    assert len(client.sent) == 1
