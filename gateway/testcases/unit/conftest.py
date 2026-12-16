import json
from collections import deque
from types import SimpleNamespace

import pytest

from gateway.config_loader import ROOT, load_config
from gateway.mqtt.executor import Executor

OK = SimpleNamespace(is_failure=False)
BAD = SimpleNamespace(is_failure=True)


def pytest_addoption(parser):
    parser.getgroup("gateway").addoption("--flow-manual", action="store_true",
                                         help="离线流程的 manual 步骤等待人工输入 YES")


class FakeClient:
    def __init__(self):
        self.now = 0.0
        self.queue = deque()
        self.sent = []
        self.subs = []
        self.conn = self.sub = OK
        self.rc = 0
        self.ack = True
        self.reply = None
        self.closed = False

    def connect(self, host, port, keepalive):
        if self.conn:
            self.queue.append(lambda: self.on_connect(self, None, {}, self.conn, None))
        return 0

    def subscribe(self, topic, qos):
        self.subs.append(topic)
        if self.sub:
            self.queue.append(lambda: self.on_subscribe(self, None, 42, [self.sub], None))
        return 0, 42

    def publish(self, topic, wire, qos, retain):
        assert not retain
        self.sent.append((topic, wire))
        mid = len(self.sent)
        if self.reply:
            self.reply(json.loads(wire))
        if not self.rc and self.ack:
            def confirm():
                self.on_publish(self, None, mid, OK, None)
            if qos:
                self.queue.append(confirm)
            else:
                confirm()
        return SimpleNamespace(mid=mid, rc=self.rc)

    def receive(self, data, topic="up", retain=False):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        msg = SimpleNamespace(payload=raw, topic=topic, retain=retain, dup=False)
        self.queue.append(lambda: self.on_message(self, None, msg))

    def loop(self, timeout):
        if self.queue:
            return self.queue.popleft()() or 0
        self.now += timeout
        return 0

    def disconnect(self):
        self.closed = True


@pytest.fixture
def sample():
    return json.loads((ROOT / "fixtures/mqtt_samples/config_get.json").read_text(encoding="utf8"))


@pytest.fixture
def client():
    return FakeClient()


@pytest.fixture
def settings(monkeypatch):
    for name in ("HOST", "USERNAME", "PASSWORD"):
        monkeypatch.setenv("MQTT_" + name, "offline")
    return load_config(ROOT / "config/gateway.example.yaml")["mqtt"]


@pytest.fixture
def executor(client, settings):
    return Executor(settings, factory=lambda _: client, clock=lambda: client.now, wall=lambda: 1000 + client.now)


@pytest.fixture
def ready(executor):
    executor.connect()
    executor.subscribe("up")
    return executor


@pytest.fixture
def send(ready):
    def publish(key="a", timeout=2, **kwargs):
        return ready.publish("down", {"taskId": key}, response_topic="up",
                             match={"taskId": key}, timeout=timeout, **kwargs)
    return publish
