"""pytest 每条 YAML 生成一条离线测试，始终使用 FakeClient。"""
import json

import pytest

from gateway.config_loader import ROOT
from gateway.console import Console, emit
from gateway.report.report_generator import write_report
from gateway.yaml_cases import load_cases
from gateway.yaml_runner import equal, run_case


@pytest.mark.parametrize("case", load_cases(), ids=lambda case: case["id"])
def test_yaml(case, client, executor, sample):
    console = Console()
    executor.notify = console
    console("connecting")
    console.case(case["id"], "离线模拟 · " + case["name"], case["usbmac"], case["timeout"])

    def reply(wire):
        if isinstance(case["mock"], dict):
            client.receive(case["mock"], case["request"]["response_topic"])
            return
        if case["mock"] == "silence" or client.sent[-1][0] != f"VS/DOWNLINK/GE/CONFIG/{case['usbmac']}":
            return
        response = dict(sample) if case["mock"] == "success" else {"action": "get", "result": 0}
        response["usbmac"] = case["usbmac"]
        if "taskId" in wire:
            response["taskId"] = wire["taskId"]
        else:
            response.pop("taskId", None)
        client.receive(response, f"VS/UPLINK/GE/CONFIG/RSP/{case['usbmac']}")

    if case["generic"] and not isinstance(case["mock"], dict) and case["mock"] != "silence":
        pytest.skip("自定义指令离线测试需提供 mock 响应映射")
    client.reply = reply
    try:
        result = run_case(executor, case)
    finally:
        executor.close()
    result.update(mode="OFFLINE", mock=case["mock"])
    if case["generic"]:
        result["command"] = case["name"]
    for check in result["checks"]:
        emit(f"{'✓' if check['passed'] else '[FAIL]'} {check['field']} {check['op']}")
    if executor.tasks:
        emit(f"测试耗时：{executor.tasks[0].elapsed:.3f} 秒（模拟时钟）")
    path = write_report(case["id"], result, executor, ROOT / "reports/yaml")
    print(f"离线模拟 {case['id']} {case['name']} · {result['status']} · {path}")
    if result["status"] == "UNVERIFIED":
        pytest.skip(result["reason"])
    if result["status"] != "PASS":
        pytest.fail(f"{case['id']} {result['reason']}，报告 {path}", pytrace=False)
    assert len(client.sent) == 1
    topic, wire = client.sent[0]
    assert topic == case["request"]["topic"]
    assert equal(json.loads(wire), case["request"]["payload"])
