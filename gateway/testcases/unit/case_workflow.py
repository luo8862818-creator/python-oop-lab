"""独立内存连接，复用第三阶段 OTA 流与 CONFIG 样本。"""
from itertools import zip_longest

import pytest

from case_ota import stream
from conftest import FakeClient
from gateway.config_loader import ROOT
from gateway.console import Console, emit
from gateway.mqtt.session import MqttSession
from gateway.report.report_generator import write_report
from gateway.workflow import Workflow, expanded_steps, load_flows

FLOWS = load_flows()


class Broker:
    def __init__(self, sample):
        self.clients = []
        self.sample = sample
        self.manual_steps = []

    def connect(self, settings):
        client = FakeClient()
        self.clients.append(client)
        return client

    def manual(self, prompt):
        emit("离线模拟 · 已确认")
        self.manual_steps.append(prompt)
        return True

    def configure(self, profile, cmd):
        client = self.clients[-1]
        topic = cmd["request"]["response_topic"]

        def reply(wire):
            if isinstance(profile, dict):
                client.receive(profile, topic)
                return
            if profile == "silence":
                return
            if profile == "disconnect":
                client.queue.append(lambda: 7)
                return
            if profile in ("success", "rejected"):
                data = dict(self.sample) if profile == "success" else {"action": "get", "result": 0}
                data.update(usbmac=wire["usbmac"])
                if "taskId" in wire:
                    data["taskId"] = wire["taskId"]
                else:
                    data.pop("taskId", None)
                client.receive(data, topic)
                return
            if profile in ("mixed", "partial"):
                streams = [stream(dict(wire, device=[device]),
                                  "interrupted" if index and profile == "mixed" else "ok", cmd["usbmac"])
                           for index, device in enumerate(wire["device"])]
                if profile == "partial":
                    # 精简进度序列，明确模拟第二台传输到 100% 后不再返回结果。
                    streams = [[s[9], s[-2], s[-1]] for s in streams]
                    streams[-1].pop()
                frames = [f for group in zip_longest(*streams) for f in group if f]
            else:
                frames = stream(wire, profile, cmd["usbmac"])
            # 每轮只排一帧，使并发任务的响应在同一个客户端上交错到达。
            frames = iter(frames)

            def pump():
                frame = next(frames, None)
                if frame:
                    client.receive(frame, topic)
                    client.queue.append(pump)

            client.queue.append(pump)

        client.reply = reply


@pytest.mark.parametrize("case_id", FLOWS)
def test_flow(case_id, settings, sample, request):
    broker = Broker(sample)
    session = MqttSession(settings, factory=broker.connect, retry_delay=0.03, notify=Console())
    def manual(prompt):
        if not request.config.getoption("--flow-manual"):
            return broker.manual(prompt)
        broker.manual_steps.append(prompt)
        try:
            return input("请输入 YES 确认继续：").strip() == "YES"
        except (OSError, EOFError):
            return False

    runner = Workflow(session, simulate=broker.configure, manual=manual)
    row = FLOWS[case_id]
    emit(f"离线模拟 · {case_id} · {row['name']}")
    try:
        result = runner.run(row)
    finally:
        session.close()
    records = session.records((0, 0))
    path = write_report(case_id, result, records, ROOT / "reports/flows")
    emit(f"{result['status']} {result['reason']} · {path}")
    assert len(records.tasks) == sum(len(c.sent) for c in broker.clients)
    if result["status"] == "BLOCKED":
        pytest.skip(result["reason"])
    if case_id == "FLOW-003":
        assert [len(c.sent) for c in broker.clients] == [1, 1]
        assert broker.clients[0].subs == broker.clients[1].subs
    if case_id == "FLOW-004":
        assert len(broker.manual_steps) == 1
    if case_id == "FLOW-002":
        assert records.events[0]["payload"]["target"] != records.events[1]["payload"]["target"]
    if case_id == "FLOW-006":
        assert result["status"] == "UNVERIFIED" and any(e["kind"] == "AMBIGUOUS" for e in records.events)
    if result["status"] == "UNVERIFIED":
        pytest.skip(result["reason"])
    assert result["status"] == "PASS", result["reason"]
    assert len(result["steps"]) == len(list(expanded_steps(row["steps"])))
    if case_id == "FLOW-008":
        assert len({t.payload["taskId"] for t in records.tasks}) == len(records.tasks) == 3
    assert all(s["elapsed"] >= 0 and s["output"] is not None for s in result["steps"])
