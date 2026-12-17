import json
from types import SimpleNamespace
from uuid import UUID

import pytest
import yaml

from bedband.config_loader import broadcast_only, load_config, sleep_only
from bedband.mqtt.message_collector import Collector
from bedband.mqtt.mqtt_client import capture
from bedband.mqtt.sleep_request import publish_sleep_requests
from bedband.report.summary import details
from bedband.validators.gateway import evaluate
from case_mqtt import StubBroker
from conftest import packet


class SleepGateway(StubBroker):
    def __init__(self, collector, *, echo=False, rc=0):
        super().__init__(None)
        self.sent = []
        self.echo = echo
        self.rc = rc
        self.c = collector
        self.topics = {v: k for k, v in collector.channels.items()}

    def publish(self, topic, payload, qos, retain):
        assert topic == self.topics["connect_command"]
        assert qos == 0 and retain is False
        self.sent.append(json.loads(payload))
        return SimpleNamespace(rc=self.rc)

    def loop(self, timeout):
        self.now += 1
        if self.now == 4 and not self.rc:
            for cmd in self.sent:
                if self.echo:
                    self.emit("connect_command", cmd)
                p = packet(self.c.config, mac=cmd["data"]["mac"], taskId=cmd["taskId"])
                self.emit("connect_response", dict(p, action="datasync", result=1))
                self.emit("sleep_sync", p)
        return 0

    def emit(self, channel, data):
        self.on_message(self, None, SimpleNamespace(topic=self.topics[channel],
                                                    payload=json.dumps(data), retain=False))


@pytest.mark.parametrize("echo", [True, False])
def test_enter_selected_targets(config, tmp_path, monkeypatch, echo):
    config["capture"].update(sleep_trigger="enter", sleep_duration_seconds=6)
    sleep_only(config)
    c = Collector(config, tmp_path)
    broker = SleepGateway(c, echo=echo)
    monkeypatch.setattr("time.time", lambda: 1797313863.25 + broker.now)
    capture(c, client=broker, clock=lambda: broker.now, sleep=lambda _: None,
            check_enter=lambda: broker.now >= 3, progress=True)
    assert broker.now == 6 and c.subscribed_at == 1797313863.25
    assert len(broker.sent) == len(c.devices) == len(set(cmd["taskId"] for cmd in broker.sent))
    r = evaluate(c)
    assert r["status"] == "PASS"
    for mac, cmd in zip(c.devices, broker.sent):
        assert UUID(cmd["taskId"]).version == 4 and cmd["type"] == "cmd"
        assert cmd["data"] == dict(usbmac=config["gateway"]["usbmac"], action="datasync",
                                   mac=mac.lower(), dev_type=2, uuid_type=2, now_tz=32,
                                   now_timestamp=1797313866250, start_timestamp=1797313863250,
                                   end_timestamp=1797313866250,
                                   service_uuid="b75c49d204a34071a0b5358501008307",
                                   write_uuid="b75c49d204a34071a0b5358502008307",
                                   notify_uuid="b75c49d204a34071a0b5358503008307")
        event, = r["devices"][mac]["connection_events"]
        assert len(event["commands"]) == len(event["requested_ranges"]) == 1
        assert len(event["echoes"]) == int(echo)
    summary_text = details(r)
    assert "回车下发历史同步" in summary_text and "同步成功" in summary_text
    assert "2026-12-15 13:51:03.250 – 2026-12-15 13:51:06.250" in summary_text


@pytest.mark.parametrize("mode", ["miniapp", "broadcast", "full", "no_key"])
def test_no_unrequested_publish(config, tmp_path, mode):
    config["capture"].update(sleep_trigger="miniapp" if mode == "miniapp" else "enter",
                             duration_seconds=5, wait_for_operator_trigger=False)
    if mode == "broadcast":
        broadcast_only(config)
    elif mode != "full":
        sleep_only(config, 5)
    c = Collector(config, tmp_path)
    broker = SleepGateway(c)
    capture(c, client=broker, clock=lambda: broker.now, sleep=lambda _: None,
            check_enter=lambda: mode != "no_key")
    assert not broker.sent and not c.requests
    if mode == "no_key":
        assert "未下发" in details(evaluate(c))


@pytest.mark.parametrize("rc", [0, 4])
def test_unrelated_task_cannot_pass(config, tmp_path, rc):
    config["capture"]["sleep_trigger"] = "enter"
    mac = config["devices"]["include"][0]
    sleep_only(config, 6, mac)
    c = Collector(config, tmp_path)
    broker = SleepGateway(c, rc=rc)
    publish_sleep_requests(broker, c)
    assert not broker.sent
    c.subscribed_at = c.started_at - 1
    publish_sleep_requests(broker, c)
    publish_sleep_requests(broker, c)
    assert len(broker.sent) == 1 and broker.sent[0]["data"]["mac"] == mac.lower()
    c.receive(broker.topics["sleep_sync"], json.dumps(packet(config)))
    result = evaluate(c)
    assert result["status"] == "FAIL"
    assert ("提交失败" if rc else "未收到本轮脚本请求") in details(result)


def test_old_config_and_duration_override(config, tmp_path):
    path = tmp_path / "config.yaml"
    del config["capture"]["sleep_trigger"], config["capture"]["sleep_duration_seconds"]
    config["capture"]["duration_seconds"] = 88
    path.write_text(yaml.safe_dump(config), encoding="utf8")
    old = load_config(path)
    assert old["capture"]["sleep_trigger"] == "miniapp"
    assert old["capture"]["sleep_duration_seconds"] == 88
    sleep_only(old, 7)
    assert old["capture"]["duration_seconds"] == 7
    for key, bad in (("sleep_trigger", "auto"), ("sleep_duration_seconds", 0)):
        config["capture"][key] = bad
        path.write_text(yaml.safe_dump(config), encoding="utf8")
        with pytest.raises(ValueError, match=key):
            load_config(path)
        del config["capture"][key]


def test_manual_reconnect(config, tmp_path, monkeypatch):
    config["capture"]["sleep_trigger"] = "enter"
    sleep_only(config, 6, config["devices"]["include"][0])
    c = Collector(config, tmp_path)

    class ReconnectingGateway(SleepGateway):
        def loop(self, timeout):
            super().loop(timeout)
            return 7 if self.now in (1, 3) else 0

    broker = ReconnectingGateway(c)
    monkeypatch.setattr("time.time", lambda: 100 + broker.now)
    capture(c, client=broker, clock=lambda: broker.now, sleep=lambda _: None,
            check_enter=lambda: True)
    assert len(broker.calls) == 3 and len(broker.sent) == 1
    assert broker.sent[0]["data"]["start_timestamp"] == 100000
    assert broker.sent[0]["data"]["end_timestamp"] == 102000
    assert evaluate(c)["status"] == "PASS"


def test_interrupt_during_publish(config, tmp_path, monkeypatch):
    config["capture"]["sleep_trigger"] = "enter"
    sleep_only(config, 5)
    c = Collector(config, tmp_path)

    class InterruptedGateway(SleepGateway):
        def publish(self, *args, **kwargs):
            raise KeyboardInterrupt

    broker = InterruptedGateway(c)
    monkeypatch.setattr("time.time", lambda: 100 + broker.now)
    with pytest.raises(KeyboardInterrupt):
        capture(c, client=broker, clock=lambda: broker.now, check_enter=lambda: True)
    summary_text = details(evaluate(c))
    assert "手动停止" in summary_text and "提交中断" in summary_text
