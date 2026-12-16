import base64
import json
from types import SimpleNamespace

import pytest

from bedband.config_loader import broadcast_only, sleep_only
from bedband.mqtt.message_collector import Collector
from bedband.mqtt.mqtt_client import capture, make_client
from bedband.report.html_report import render_html
from bedband.report.report_generator import console_text
from bedband.validators.gateway import evaluate
from conftest import adv, packet


def test_raw(config, tmp_path):
    c = Collector(config, tmp_path)
    topic = next(iter(c.channels))
    mac = next(iter(c.devices))
    config["mqtt"]["password"] = "private-value"
    for raw in [b"bad json", b"\xff", b"[]", b'{"usbmac":"000000000000"}']:
        c.receive(topic, raw)
    c.receive(topic, json.dumps(dict(usbmac=config["gateway"]["usbmac"], device=[
        None, {"mac": mac, "adv": "xx"}, {"mac": mac, "adv": adv(mac)}])))
    rows = [json.loads(s) for s in next(tmp_path.glob("mqtt_raw*")).read_text().splitlines()]
    assert len(rows) == 5 and len(c.errors) == 5
    assert base64.b64decode(rows[1]["payload_base64"]) == b"\xff"
    assert c.devices[mac]["broadcast"][1]["parsed"]["presence"] == 2
    assert all("private-value" not in f.read_text() for f in tmp_path.iterdir())


def test_real_client_constructor(config):
    assert make_client(config["mqtt"]).connect_timeout == config["mqtt"]["connect_timeout_seconds"]


class StubBroker:
    now = 0
    closed = False
    failure = False

    def __init__(self, p):
        self.p = p
        self.calls = []

    def connect(self, *args):
        return self.reconnect()

    def reconnect(self):
        self.on_connect(self, None, None, SimpleNamespace(is_failure=False), None)
        return 0

    def subscribe(self, topics):
        self.calls.append(topics)
        self.on_subscribe(self, None, 1, [SimpleNamespace(is_failure=self.failure)] * len(topics), None)
        return 0, 1

    def loop(self, timeout):
        self.now += 1
        if len(self.calls) == 1:
            return 7
        self.on_message(self, None, SimpleNamespace(topic=self.calls[-1][2][0],
                        payload=json.dumps(self.p).encode(), retain=False))
        return 0

    def disconnect(self):
        self.closed = True


def test_resubscribe(config, tmp_path, capsys):
    config["capture"].update(wait_for_operator_trigger=False, duration_seconds=2)
    c = Collector(config, tmp_path)
    broker = StubBroker(packet(config))
    capture(c, client=broker, clock=lambda: broker.now, sleep=lambda _: None)
    assert "订阅已确认" not in capsys.readouterr().out
    assert broker.closed and len(broker.calls) == 2
    assert c.started_at <= c.subscribed_at <= c.ended_at and c.stop_reason == "到时结束"
    assert broker.calls[0] == broker.calls[1] and len(broker.calls[0]) == 3
    assert len(c.interruptions) == 1 and c.messages == 1 and not c.errors
    assert c.devices[broker.p["mac"]]["sleep_sync"][0]["item"] == broker.p


@pytest.mark.parametrize("states, expected", [([], "FAIL"), ([2], "FAIL"), ([1, 2], "PASS")])
def test_broadcast_window(config, tmp_path, capsys, states, expected):
    broadcast_only(config, 12)
    c = Collector(config, tmp_path)
    topic = f"VS/UPLINK/GE/BROADCAST/{config['gateway']['usbmac']}"

    class BroadcastBroker(StubBroker):
        def loop(self, timeout):
            self.now += 1
            if self.now <= len(states):
                items = [dict(mac=mac, rssi=-65, adv=adv(mac, states[self.now - 1])) for mac in c.devices]
                payload = json.dumps(dict(usbmac=config["gateway"]["usbmac"], device=items))
                self.on_message(self, None, SimpleNamespace(topic=topic, payload=payload, retain=False))
            return 0

    broker = BroadcastBroker(None)
    capture(c, client=broker, clock=lambda: broker.now, sleep=lambda _: None, progress=True)
    assert broker.calls == [[(topic, config["mqtt"]["qos"])]]
    assert broker.closed and broker.now == 12
    output = capsys.readouterr().out
    assert "订阅已确认" in output and "剩余 2 秒" in output and "小程序" not in output
    assert "再起身" in output and "无人（离床）" in output
    assert output.count("RSSI=-65") == len(states) * len(c.devices)
    assert f"目标广播 {len(states) * len(c.devices)} 条" in output
    result = evaluate(c)
    assert result["status"] == expected
    assert ("未知状态不算离床" in render_html(result)) == (states == [2])
    report = console_text(result)
    assert "广播" in report and "连接数据" not in report and "睡眠同步" not in report
    assert all(f["channel"] == "broadcast" for f in result["failures"])


def test_failed_suback(config, tmp_path):
    config["capture"]["wait_for_operator_trigger"] = False
    config["mqtt"]["reconnect"]["max_attempts"] = 1
    c = Collector(config, tmp_path)
    broker = StubBroker(packet(config))
    broker.failure = True
    capture(c, client=broker, sleep=lambda _: None)
    assert broker.closed and len(broker.calls) == 2
    assert "SUBACK" in c.errors[0]["reason"]
    assert c.subscribed_at is None and c.stop_reason == "采集失败"


def test_interrupted_capture(config, tmp_path):
    sleep_only(config)
    c = Collector(config, tmp_path)

    class InterruptBroker(StubBroker):
        def loop(self, timeout):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        capture(c, client=InterruptBroker(None))
    timing = evaluate(c)["timing"]
    assert timing["started_at"] <= timing["subscribed_at"] <= timing["ended_at"]
    assert timing["stop_reason"] == "手动停止"


def test_idle_sleep_hint(config, tmp_path, capsys):
    sleep_only(config, 21)
    c = Collector(config, tmp_path)

    class IdleBroker(StubBroker):
        def loop(self, timeout):
            self.now += 1
            return 0

    broker = IdleBroker(None)
    capture(c, client=broker, clock=lambda: broker.now, sleep=lambda _: None, progress=True)
    output = capsys.readouterr().out
    assert "按一次 Ctrl+C" in output and output.count("尚未收到连接或同步消息") == 1
    assert c.messages == 0 and c.stop_reason == "到时结束"


def test_optional_and_retained(config, tmp_path):
    config["mqtt"]["topics"]["connect_response"]["enabled"] = True
    c = Collector(config, tmp_path)
    topics = {v: k for k, v in c.channels.items()}
    p = packet(config)
    mac = p["mac"]
    c.receive(topics["sleep_sync"], json.dumps(p), retained=True)
    assert not c.devices[mac]["sleep_sync"]
    rsp = dict(usbmac=p["usbmac"], mac=mac, taskId=p["taskId"], result=1)
    c.receive(topics["connect_response"], json.dumps(rsp))
    assert c.devices[mac]["connect_response"][0]["item"] == rsp
    assert c.messages == 2


def test_sleep_trace(config, tmp_path, capsys, samples):
    mac = config["devices"]["include"][0]
    sleep_only(config, 6, mac.lower())
    c = Collector(config, tmp_path)
    topics = {name: t for t, name in c.channels.items()}
    usb = config["gateway"]["usbmac"]
    assert topics["connect_command"] == f"VS/DOWNLINK/GE/CONNECT/{usb}"
    assert "broadcast" not in topics
    task = samples["sync"][0]["taskId"]
    fields = dict(usbmac=usb, mac=mac, action="datasync")
    cmd = dict(type="cmd", taskId=task, data=dict(**fields, userId="private-id"))
    rsp = dict(taskId=task, **fields, result=1)
    waveform = dict(usbmac=usb, device=[dict(samples["connected"]["device"][0], mac=mac)])
    messages = [("connect_command", cmd), ("connect_response", rsp), ("connected_data", waveform)]
    messages.extend(("sleep_sync", dict(p, usbmac=usb, mac=mac)) for p in samples["sync"])

    class SleepBroker(StubBroker):
        def loop(self, timeout):
            name, obj = messages[self.now]
            self.now += 1
            self.on_message(self, None, SimpleNamespace(topic=topics[name], payload=json.dumps(obj), retain=False))
            return 0

    broker = SleepBroker(None)
    capture(c, client=broker, clock=lambda: broker.now, sleep=lambda _: None, progress=True)
    output = capsys.readouterr().out
    assert "不要等倒计时结束" in output and "不要求离床" in output
    for label in ("后台下发", "网关响应", "result=1 成功", "实时数据", "呼吸波形", "睡眠同步", "syncResult=complete"):
        assert label in output
    assert all("private-id" not in path.read_text() for path in tmp_path.iterdir())
    result = evaluate(c)
    assert result["status"] == "PASS"
    event, = result["devices"][mac]["connection_events"]
    assert len(event["commands"]) == 1 and event["responses"][0]["result"] == 1
    assert event["packets"] == 3 and event["items"] == 25
    task_result, = result["devices"][mac]["sleep_sync"]["tasks"]
    assert task_result["mqtt_status"] == task_result["history"]["status"] == "PASS"
    assert task_result["history"]["expected"] == task_result["history"]["actual"] == 23
    assert "同步包=3 记录=25 PASS" in console_text(result)


def test_sleep_unmatched_events(config, tmp_path):
    p = packet(config)
    sleep_only(config, mac=p["mac"])
    c = Collector(config, tmp_path)
    topics = {name: t for t, name in c.channels.items()}
    fields = dict(usbmac=p["usbmac"], mac=p["mac"], action="datasync")
    cmd = dict(type="cmd", taskId=p["taskId"], data=fields)
    c.receive(topics["connect_command"], json.dumps(cmd), retained=True)
    c.receive(topics["connect_command"], json.dumps(dict(cmd, taskId="other")))
    c.receive(topics["connect_response"], json.dumps(dict(**fields, taskId=p["taskId"], result=0)))
    c.receive(topics["sleep_sync"], json.dumps(dict(p, connResult=0, syncData=[])))
    result = evaluate(c)
    sent, failed = result["devices"][p["mac"]]["connection_events"]
    assert sent["commands"] and not sent["responses"] and "packets" not in sent
    assert not failed["commands"] and failed["responses"][0]["result"] == 0
    assert failed["sync_status"] == result["status"] == "FAIL"
    with pytest.raises(ValueError):
        sleep_only(config, mac=config["devices"]["exclude"][0])
