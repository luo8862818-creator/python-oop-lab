"""内存 Broker，模拟输入由 mock 决定，不从 expect 或 assertions 生成。"""
import json
from itertools import zip_longest

import pytest

from gateway.config_loader import ROOT
from gateway.console import Console, emit
from gateway.mqtt.session import MqttSession
from gateway.ota_runner import run_ota
from gateway.protocol.ota import prepare, scenarios
from gateway.report.report_generator import write_report

ROWS = scenarios()


def stream(payload, profile, usbmac):
    base = dict(usbmac=usbmac)
    if "taskId" in payload:
        base.update(taskId=payload["taskId"])
    if profile == "bad_request":
        return [dict(base, target="", msgType="result", result="0")]
    if len(payload["device"]) > 1:
        streams = [stream(dict(payload, device=[d]), profile, usbmac) for d in payload["device"]]
        return [m for group in zip_longest(*streams) for m in group if m]
    mac = payload["device"][0]["mac"].lower()
    base.update(target=payload["target"], mac=":".join(mac[i:i+2] for i in range(0, 12, 2)))
    stop = 50 if profile == "download_error" else 100
    data = [dict(base, msgType="progress", downloadPercent=f"{n}%") for n in range(10, stop + 1, 10)]
    if profile != "download_error":
        end = {"offline_device": 0, "interrupted": 30, "pause": 30, "ok": 100}[profile]
        data += [dict(base, msgType="progress", downloadPercent="100%", transferPercent=f"{n}%")
                 for n in range(0, end + 1, 10)]
    if profile != "pause":
        data.append(dict(data[-1], msgType="result", result="1" if profile == "ok" else "0"))
    return data


class Simulation:
    def __init__(self, client, row):
        self.client = client
        self.row = row
        self.count = 0
        self.pending = []
        self.actions = []
        self.topic = "VS/UPLINK/GE/OTA/RSP/4851FFFFFF01"

    def reply(self, wire):
        profile = self.row["commands"][self.count]["mock"]
        self.count += 1
        messages = stream(wire, profile, "4851FFFFFF01")
        if self.row.get("flow") == "parallel":
            self.pending.append(messages)
            if self.count != len(self.row["commands"]):
                return
            messages = [m for group in zip_longest(*self.pending) for m in group if m]
        if profile == "interrupted":
            self.pending.append(messages.pop())
        if profile == "pause":
            self.pending.append(dict(messages[-1], msgType="result", result="1", transferPercent="100%"))
        if self.count == 2 and self.row.get("flow") == "repeat":
            messages.extend(self.pending)
        for msg in messages:
            self.client.receive(msg, self.topic)

    def intervene(self, action):
        self.actions.append(action)
        if action == "interrupt":
            self.client.receive(self.pending.pop(), self.topic)
        return True


@pytest.mark.parametrize("case_id", ROWS)
def test_ota_yaml(case_id, settings, client):
    row = ROWS[case_id]
    commands = prepare(row)
    simulation = Simulation(client, row)
    client.reply = simulation.reply
    console = Console()
    session = MqttSession(settings, factory=lambda _: client, notify=console)
    for command in commands:
        command["timeout"] = min(command["timeout"], 3)
    console.case(case_id, "离线模拟 · " + row["name"], commands[0]["usbmac"], 3)
    try:
        result = run_ota(session, row, commands, intervention=simulation.intervene)
    finally:
        session.close()
    result.update(mode="OFFLINE", interventions=simulation.actions)
    records = session.records((0, 0))
    path = write_report(case_id, result, records, ROOT / "reports/ota")
    emit(f"离线结果 {result['status']} · {result['elapsed']:.2f} 秒 · {path}")
    assert len(client.sent) == len(commands), result["reason"]
    for (topic, raw), cmd in zip(client.sent, commands):
        assert topic == "VS/DOWNLINK/GE/OTA/4851FFFFFF01"
        assert json.loads(raw) == cmd["request"]["payload"]
    if case_id == "OTA-008":
        assert simulation.actions == ["interrupt", "restore"]
    if case_id in ("OTA-004", "OTA-005"):
        first, second = records.tasks
        assert first.internal_id != second.internal_id
        assert (first.payload["taskId"] == second.payload["taskId"]) == (case_id == "OTA-004")
        assert any(e["kind"] == "AMBIGUOUS" for e in records.events) == (case_id == "OTA-004")
    if case_id == "OTA-006":
        assert [m["payload"]["target"] for m in records.events[:2]] == ["SM02", "SC02"]
    if case_id == "OTA-012":
        assert len(client.sent) == 1
        assert len(result["attempts"][0]["devices"]) == len(commands[0]["response_macs"])
        assert len({e["payload"]["taskId"] for e in records.events}) == 1
    if result["status"] == "UNVERIFIED":
        assert case_id in ("OTA-003-ID", "OTA-004", "OTA-005")
        pytest.skip(result["reason"])
    assert result["status"] == "PASS", result["reason"]
