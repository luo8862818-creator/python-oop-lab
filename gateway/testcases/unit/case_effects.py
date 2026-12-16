"""用虚拟时间驱动真实的 MQTT 分发逻辑；不存在网络或硬件调用。"""
import json
from copy import deepcopy

import pytest

from case_config_set import Device, MAC
from gateway.config_loader import ROOT
from gateway.console import Console, emit
from gateway.effects import EffectCase, scenarios, select_live
from gateway.mqtt.executor import Executor, TransportError
from gateway.mqtt.session import MqttSession
from gateway.report.report_generator import write_report

ROWS = scenarios()


class EffectDevice(Device):
    def __init__(self, client, sample, fault):
        super().__init__(client, sample)
        self.problem = fault
        self.boot_at = None
        self.persisted = deepcopy(self.state)
        self.reboots = 0
        self.booted = False

    def reply(self, request):
        if self.boot_at is not None:
            if self.client.now < self.boot_at:
                return
            self.state = deepcopy(self.persisted)
            self.booted = True
            self.boot_at = None
        if request.get("action") == "reboot":
            self.reboots += 1
            assert self.client.sent[-1][0] == "VS/DOWNLINK/GE/REBOOT/" + MAC
            if self.problem != "ack_only":
                self.boot_at = self.client.now + 7
                self.state.clear()
            if self.problem != "lost_ack":
                result = "1" if self.problem == "bad_ack" else 1
                self.client.receive(dict(request, result=result), "VS/UPLINK/GE/REBOOT/RSP/" + MAC)
            return
        super().reply(request)
        if request.get("action") == "set" and not (self.problem == "volatile" and not self.booted):
            self.persisted = deepcopy(self.state)

    def reports(self, topic, seconds):
        if topic == "VS/UPLINK/GE/BROADCAST/" + MAC:
            for n in range(1, int(seconds)):
                devices = []
                for addr, level in (("c4:d1:06:00:00:2c", -48), ("c4:d1:06:00:00:9e", -77)):
                    if self.problem == "missing_weak" and level == -77:
                        continue
                    if self.problem == "ignore_filter" or abs(level) <= self.state["filter_rssi"]:
                        devices.append(dict(mac=addr, rssi=str(level), adv="020106"))
                yield n, dict(usbmac=MAC, device=devices)
        elif topic == "VS/UPLINK/GE/ENVIRONMENT/DATA/" + MAC:
            if self.problem == "no_sensor":
                return
            if not self.state["env_report_enable"] and self.problem != "ignore_off":
                return
            period = 5 if self.problem == "fixed_period" else self.state["env_report_interval"]
            for n in range(1, int(seconds), period):
                data = dict(usbmac=MAC, temperature="31.09℃", humidity="50.6%")
                if self.problem == "invalid_data":
                    del data["humidity"]
                yield n, data


class VirtualSession(Executor):
    def __init__(self, client, settings, device):
        super().__init__(settings, factory=lambda _: client, clock=lambda: client.now,
                         wall=lambda: 1800000000 + client.now, notify=Console())
        self.device = device

    def connect(self):
        if not self.connected:
            super().connect()

    def pause(self, seconds):
        self.client.now += seconds

    def observe(self, topic, settle, seconds):
        assert topic in self.ready
        if self.device.problem == "disconnect" and not self.device.state["env_report_enable"]:
            raise TransportError("观测期间断线")
        self.pause(settle)
        start = self.clock()
        pos = len(self.events)
        self.client.receive(dict(usbmac=MAC), topic, retain=True)
        self.client.receive(dict(usbmac="FFFFFFFFFFFF"), topic)
        self.poll()
        self.poll()
        for offset, payload in self.device.reports(topic, seconds):
            self.client.now = start + offset
            self.client.receive(payload, topic)
            self.poll()
        self.client.now = start + seconds
        return self.events[pos:]


def simulate(case_id, settings, client, sample, fault=""):
    row = ROWS[case_id]
    device = EffectDevice(client, sample, fault)
    initial = deepcopy(device.state)
    session = VirtualSession(client, settings, device)
    case = EffectCase(session, row, MAC, 1, devices=row.get("offline"), allow_reboot=True,
                      clock=session.clock, pause=session.pause)
    emit(f"离线模拟 {case_id} · {row['name']}")
    try:
        result = case.run()
    finally:
        session.close()
    assert device.state == initial
    assert device.persisted == initial
    assert result["restore"] == "VERIFIED"
    assert all(json.loads(raw).get("action") in ("set", "get", "reboot") for _, raw in client.sent)
    assert device.reboots == (1 if row["kind"] == "reboot" else 0)
    return result, session


@pytest.mark.parametrize("case_id", ROWS)
def test_effect(case_id, settings, client, sample):
    result, session = simulate(case_id, settings, client, sample)
    result.update(mode="OFFLINE", virtual_seconds=session.clock())
    path = write_report(case_id, result, session, ROOT / "reports/effects")
    emit(f"{result['status']} · 恢复 {result['restore']} · {path}")
    assert result["status"] == "PASS", result["reason"]
    for obs in result["observations"]:
        if "ignored" in obs:
            assert obs["ignored"] == 2
    if case_id == "EFFECT-004":
        assert session.device.booted and result["observations"][0]["recovered"]


@pytest.mark.parametrize("case_id,fault,expected", [
    ("EFFECT-001", "missing_weak", "BLOCKED"),
    ("EFFECT-001", "ignore_filter", "FAIL"),
    ("EFFECT-002", "ignore_off", "FAIL"),
    ("EFFECT-002", "no_sensor", "FAIL"),
    ("EFFECT-002", "invalid_data", "FAIL"),
    ("EFFECT-002", "disconnect", "ERROR"),
    ("EFFECT-003", "fixed_period", "FAIL"),
    ("EFFECT-004", "volatile", "FAIL"),
    ("EFFECT-004", "ack_only", "UNVERIFIED"),
    ("EFFECT-004", "lost_ack", "TIMEOUT"),
    ("EFFECT-004", "bad_ack", "FAIL"),
])
def test_effect_failures(case_id, fault, expected, settings, client, sample):
    result, _ = simulate(case_id, settings, client, sample, fault)
    assert result["status"] == expected, result["reason"]


def test_live_effect_guard():
    assert select_live([], allow_set=True, allow_reboot=True) is None
    for ids, allow_set, allow_reboot in [
        (["EFFECT-001"], False, False), (["EFFECT-004"], True, False),
        (["EFFECT-004"], False, True), (["EFFECT-002"], True, True),
        (["EFFECT-001", "EFFECT-002"], True, False), (["all"], True, True),
    ]:
        with pytest.raises(ValueError):
            select_live(ids, allow_set=allow_set, allow_reboot=allow_reboot)
    with pytest.raises(ValueError):
        EffectCase(None, ROWS["EFFECT-004"], MAC, 1)
    for extra in ({"worker": True}, {"conflict": True}):
        with pytest.raises(ValueError):
            select_live(["EFFECT-004"], allow_set=True, allow_reboot=True, **extra)
    assert select_live(["EFFECT-004"], allow_set=True, allow_reboot=True)["kind"] == "reboot"
    assert select_live(["EFFECT-003"], allow_set=True, allow_reboot=False)["kind"] == "period"


def test_real_listener_window_offline(settings, client):
    session = MqttSession(settings, factory=lambda _: client)
    try:
        session.connect()
        session.subscribe("sensor")
        client.receive({"value": "old"}, "sensor")
        client.receive({"value": "other"}, "elsewhere")
        session.observe("sensor", 0, 0.12)
        client.receive({"value": "new"}, "sensor")
        frames = session.observe("sensor", 0, 0.12)
        assert [e["payload"]["value"] for e in frames] == ["new"]
        client.queue.append(lambda: 7)
        with pytest.raises(TransportError):
            session.observe("sensor", 0, 0.2)
    finally:
        session.close()


def test_missing_interval_does_not_write(settings, client, sample):
    device = EffectDevice(client, sample, "")
    del device.state["env_report_interval"]
    session = VirtualSession(client, settings, device)
    try:
        result = EffectCase(session, ROWS["EFFECT-003"], MAC, 1).run()
    finally:
        session.close()
    assert result["status"] == "BLOCKED"
    assert not device.writes


def test_reboot_cannot_change_action():
    row = dict(ROWS["EFFECT-004"], override={"action": "reset_all"})
    with pytest.raises(ValueError):
        EffectCase(None, row, MAC, 1, allow_reboot=True)
