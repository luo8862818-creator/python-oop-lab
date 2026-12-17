"""有状态的内存网关。只读取实际发送的 JSON，不接收用例期望。"""
import json
from copy import deepcopy
from uuid import UUID

import pytest

from gateway.config_loader import ROOT
from gateway.config_set import ConfigSet, save_backup, scenarios, select_live
from gateway.console import Console, emit
from gateway.mqtt.session import MqttSession
from gateway.report.report_generator import write_report
from gateway.yaml_cases import read_yaml
from gateway.yaml_runner import equal

ROWS = scenarios()
MAC = "4851FFFFFF01"


class Device:
    def __init__(self, client, sample):
        self.client = client
        client.reply = self.reply
        self.state = dict(sample, **read_yaml(ROOT / "fixtures/mqtt_samples/config_state.yaml"))
        for key in ("action", "taskId", "usbmac", "result"):
            self.state.pop(key, None)
        self.writes = 0
        self.fault = ""

    def reply(self, request):
        action = request.get("action")
        data = {"usbmac": MAC, "result": 1, "action": "get" if action == "get" else "set"}
        if "taskId" in request:
            data["taskId"] = request["taskId"]
        if action == "get":
            data.update(self.state)
        else:
            self.writes += 1
            bounds = {"filter_rssi": (0, 100), "env_report_enable": (0, 1),
                      "scan_report_time": (1, float("inf")),
                      "env_report_interval": (1, float("inf")),
                      "net_log_level": (0, 3), "net_log_enable": (0, 1),
                      "scan_after_conn_enable": (0, 1), "scan_duty_after_conn": (1, 50)}
            patch = {k: v for k, v in request.items() if k not in ("action", "taskId", "usbmac")}
            valid = (action == "set" and request.get("taskId") and request.get("usbmac") == MAC
                     and patch and all(k in bounds and type(v) is int and bounds[k][0] <= v <= bounds[k][1]
                                       for k, v in patch.items()))
            if self.writes == 2 and self.fault == "restore_rejected":
                valid = False
            if valid:
                self.state.update(patch)
            else:
                data["result"] = 0
            if self.writes == 1:
                if self.fault == "silent":
                    return
                if self.fault == "wrong_type":
                    data["result"] = "1"
                if self.fault == "wrong_value":
                    self.state["filter_rssi"] = 71
                if self.fault == "side_effect":
                    self.state["scan_report_time"] = 123
                if self.fault == "partial":
                    self.state["filter_rssi"] = patch["filter_rssi"]
            elif self.fault == "silent_restore":
                return
        self.client.receive(data, "VS/UPLINK/GE/CONFIG/RSP/" + MAC)


@pytest.mark.parametrize("case_id", ROWS)
def test_config_set(case_id, settings, client, sample):
    device = Device(client, sample)
    before = deepcopy(device.state)
    console = Console()
    session = MqttSession(settings, factory=lambda _: client, notify=console)
    case = ConfigSet(session, ROWS[case_id], MAC, 2)
    console.case(case_id, "离线模拟 · " + case.row["name"], MAC, case.timeout)
    try:
        result = case.run()
    finally:
        session.close()
    result["mode"] = "OFFLINE"
    path = write_report(case_id, result, session.records((0, 0)), ROOT / "reports/config")
    emit(f"{result['status']} · 恢复 {result['restore']} · {path}")
    assert equal(device.state, before)
    requests = [json.loads(raw) for _, raw in client.sent]
    assert requests[0]["action"] == requests[-1]["action"] == "get"
    ids = [UUID(r["taskId"]) for r in requests if "taskId" in r]
    assert all(uid.version == 4 for uid in ids) and len(set(ids)) == len(ids)
    for key in case.row.get("delete", []):
        assert key not in requests[1]
    for key, value in case.patch.items():
        assert equal(requests[1][key], value)
    if result["status"] == "UNVERIFIED":
        assert case.row["expect"] == "observe"
        pytest.skip(result["reason"])
    assert result["status"] == "PASS", result["reason"]
    if case.row["expect"] == "accepted":
        assert result["restore"] == "VERIFIED" and device.writes == 2
        assert result["readback"] == case.patch
        assert set(requests[-2]) == set(case.patch) | {"taskId", "usbmac", "action"}
    else:
        assert result["business"] == "FAILED" and device.writes == 1


@pytest.mark.parametrize("fault,status,restore", [
    ("silent", "TIMEOUT", "VERIFIED"),
    ("wrong_type", "FAIL", "VERIFIED"),
    ("wrong_value", "FAIL", "VERIFIED"),
    ("side_effect", "FAIL", "FAILED"),
    ("restore_rejected", "FAIL", "FAILED"),
    ("silent_restore", "FAIL", "VERIFIED"),
    ("assertion", "FAIL", "VERIFIED"),
    ("interrupted", "ERROR", "VERIFIED"),
    ("partial", "UNVERIFIED", "VERIFIED"),
    ("weak_match", "UNVERIFIED", "VERIFIED"),
])
def test_rollback_faults(fault, status, restore, client, sample, settings, monkeypatch):
    device = Device(client, sample)
    device.fault = "partial" if fault == "weak_match" else fault
    initial = deepcopy(device.state)
    session = MqttSession(settings, factory=lambda _: client)
    row = deepcopy(ROWS[{"partial": "SET-017", "weak_match": "SET-014"}.get(fault, "SET-001")])
    if fault == "assertion":
        row["verify"][0]["value"] = 123
    case = ConfigSet(session, row, MAC, 0.3)
    if fault == "interrupted":
        original_read = case.read

        def interrupt(label):
            if label == "SET 后 GET":
                raise KeyboardInterrupt
            return original_read(label)
        monkeypatch.setattr(case, "read", interrupt)
    try:
        if fault == "interrupted":
            with pytest.raises(KeyboardInterrupt):
                case.run()
        else:
            case.run()
    finally:
        session.close()
    assert case.report["status"] == status and case.report["restore"] == restore
    assert device.writes == 2
    assert equal(initial, device.state) == (restore == "VERIFIED")


def test_no_write_without_original(client, sample, settings):
    device = Device(client, sample)
    del device.state["filter_rssi"]
    session = MqttSession(settings, factory=lambda _: client)
    try:
        result = ConfigSet(session, ROWS["SET-001"], MAC, 1).run()
    finally:
        session.close()
    assert result["status"] == "BLOCKED" and not device.writes


def test_live_guard():
    assert select_live(False, ["SET-001"]) is None
    assert select_live(True, ["SET-001"]) == ROWS["SET-001"]
    for ids in ([], ["ALL"], ["SET-001", "SET-002"], ["GET-001"]):
        with pytest.raises(ValueError):
            select_live(True, ids)
    with pytest.raises(ValueError):
        select_live(True, ["SET-001"], worker=True)
    for key in ("mqtt_server", "wifi_server", "auto_reset_time", "auto_reboot_enable", "action"):
        with pytest.raises(ValueError):
            ConfigSet(None, dict(ROWS["SET-001"], override={key: 1}), MAC, 1)


@pytest.mark.parametrize("writable", [True, False])
def test_backup_before_writing(client, sample, settings, tmp_path, writable):
    device = Device(client, sample)
    session = MqttSession(settings, factory=lambda _: client)

    def backup(case_id, mac, original):
        assert device.writes == 0
        if not writable:
            raise PermissionError
        return save_backup(case_id, mac, original, tmp_path)

    try:
        result = ConfigSet(session, ROWS["SET-015"], MAC, 1, save_original=backup).run()
    finally:
        session.close()
    if writable:
        data = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf8"))
        assert data["usbmac"] == MAC and data["case_id"] == "SET-015"
        assert data["original"] == {"filter_rssi": 90, "env_report_enable": 1, "net_log_level": 2}
        assert result["restore"] == "VERIFIED"
    else:
        assert result["status"] == "BLOCKED" and device.writes == 0


def test_same_value_is_not_a_proven_change(client, sample, settings):
    device = Device(client, sample)
    device.state["filter_rssi"] = 75
    session = MqttSession(settings, factory=lambda _: client)
    try:
        result = ConfigSet(session, ROWS["SET-001"], MAC, 1).run()
    finally:
        session.close()
    assert result["status"] == "UNVERIFIED" and device.writes == 0


@pytest.mark.parametrize("changed", [False, True])
def test_missing_action_short_reply(client, sample, settings, changed):
    dev = Device(client, sample)
    def reply(req):
        if "action" in req:
            return dev.reply(req)
        if changed:
            dev.state["filter_rssi"] = req["filter_rssi"]
        client.receive(dict(usbmac=MAC, result=0), "VS/UPLINK/GE/CONFIG/RSP/" + MAC)
    client.reply = reply
    session = MqttSession(settings, factory=lambda _: client)
    try:
        result = ConfigSet(session, ROWS["SET-012"], MAC, .25).run()
    finally:
        session.close()
    assert result["status"] == ("FAIL" if changed else "UNVERIFIED")
    assert result["readback"]["filter_rssi"] == (75 if changed else 90)
    assert dev.state["filter_rssi"] == 90 and result["restore"] == "VERIFIED"
