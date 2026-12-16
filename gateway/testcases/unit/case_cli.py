"""实机分支只注入内存客户端，绝不读取本地凭据。"""
import json

import pytest

from gateway import cli
from gateway.mqtt.session import MqttSession
from gateway.workflow import Workflow, check_route
from gateway.yaml_cases import read_yaml

MAC = "AABBCCDDEEFF"


@pytest.mark.parametrize("args", [
    "--live", "--live --case GET-001 --case GET-002", "--case GET-00",
    "--case OTA-010 --live", "--case SET-001 --live", "--case EFFECT-004 --live --set",
    "--case GET-001 --live --ota", "--case FLOW-002 --live", "--ota --case OTA-010",
    "--live --case FLOW-002 --ota", "--live --case SET-001 --set --reboot",
])
def test_reject_unsafe_selection(monkeypatch, args):
    for attr in ("run_pytest", "load_config", "MqttSession"):
        monkeypatch.setattr(cli, attr, lambda *a, **kw: pytest.fail("不应启动"))
    with pytest.raises(SystemExit) as exc:
        cli.main(args.split())
    assert exc.value.code == 2


@pytest.mark.parametrize("key,flags,expected", [
    ("OTA-010", "--ota", "--live-ota"), ("SET-001", "--set", "--live-config-set"),
    ("EFFECT-004", "--set --reboot", "--live-reboot"),
])
def test_special_routes(monkeypatch, key, flags, expected):
    calls = []
    monkeypatch.setattr(cli, "run_pytest", lambda *args: calls.append(args))
    cli.main(["--live", "--case", key, *flags.split()])
    assert len(calls) == 1 and expected in calls[0] and key in calls[0]


@pytest.mark.parametrize("key,count", [("GET-001", 1), ("FLOW-001", 2), ("FLOW-008", 3)])
def test_live_path_in_memory(monkeypatch, key, count, client, settings, sample, tmp_path):
    monkeypatch.setattr(cli, "load_config", lambda: dict(gateway=dict(usbmac=MAC),
                        mqtt=settings, response_timeout_seconds=2))
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "MqttSession", lambda cfg, **kw: MqttSession(cfg, factory=lambda _: client))

    def reply(wire):
        assert wire["usbmac"] == MAC and wire["action"] == "get"
        assert client.sent[-1][0] == f"VS/DOWNLINK/GE/CONFIG/{MAC}"
        client.receive(dict(sample, **wire), f"VS/UPLINK/GE/CONFIG/RSP/{MAC}")

    client.reply = reply
    assert cli.main(["--live", "--case", key]) == 0
    assert client.closed and len(client.sent) == count
    report = json.loads(next(tmp_path.rglob("report.json")).read_text(encoding="utf8"))
    assert report["mode"] == "LIVE" and report["case_id"] == key and report["status"] == "PASS"


@pytest.mark.parametrize("action", ["set", "reboot", "reset_all", None])
def test_no_write_via_override(action, client, settings):
    session = MqttSession(settings, factory=lambda _: client)
    flow = Workflow(session, live_config=dict(gateway=dict(usbmac=MAC), response_timeout_seconds=1))
    result = flow.run(dict(name="拒绝修改", steps=[{"publish": {
        "template": "config_get", "as": "q", "override": {"action": action}}}]))
    assert result["status"] == "FAIL" and not client.sent and not client.subs


@pytest.mark.parametrize("name", ["OTA", "REBOOT", "RESET", "CONFIG", "OTHER/OTA", "+"])
def test_no_custom_bypass(name):
    with pytest.raises(ValueError):
        check_route(dict(topic=f"VS/DOWNLINK/GE/{name}/{MAC}", payload={},
                         response_topic=f"VS/UPLINK/GE/{name}/RSP/{MAC}"), MAC, name)


def test_custom_template_without_mock(client, settings, tmp_path):
    path = tmp_path / "custom.yaml"
    path.write_text("""
id: CUSTOM-001
name: custom
template: query
final_match: {stage: done}
assertions:
  - {field: state, op: "==", value: ready}
""", encoding="utf8")
    row = cli.as_flow(read_yaml(path))
    session = MqttSession(settings, factory=lambda _: client)
    flow = Workflow(session, live_config=dict(gateway=dict(usbmac=MAC), response_timeout_seconds=2))
    flow.config["templates"]["query"] = dict(topic="VS/DOWNLINK/GE/QUERY/${usbmac}",
        response_topic="VS/UPLINK/GE/QUERY/RSP/${usbmac}", timeout=2,
        payload=dict(taskId="${taskId}", usbmac="${usbmac}"), match=["taskId", "usbmac"])

    def reply(wire):
        for stage in ("pending", "done"):
            client.receive(dict(wire, stage=stage, state="ready"), f"VS/UPLINK/GE/QUERY/RSP/{MAC}")

    client.reply = reply
    try:
        assert flow.run(row)["status"] == "FAIL" and not client.sent
        flow.allowed = "QUERY"
        result = flow.run(row)
        assert result["status"] == "PASS"
        assert result["tasks_by_name"]["query"]["response"]["stage"] == "done"
    finally:
        session.close()


@pytest.mark.parametrize("allowed,device,passes", [
    (None, "112233445566", False), ("CONNECT", "", False), ("CONNECT", "112233445566", True),
])
def test_connect_requires_local_device_and_permission(allowed, device, passes, client, settings):
    config = dict(gateway=dict(usbmac=MAC, mac=device), response_timeout_seconds=2)
    session = MqttSession(settings, factory=lambda _: client)
    flow = Workflow(session, live_config=config, allowed=allowed)

    def reply(wire):
        assert wire["data"]["usbmac"] == MAC and wire["data"]["mac"] == device
        client.receive(dict(taskId=wire["taskId"], usbmac=MAC, mac="11:22:33:44:55:66",
                            action="bcgstart", result=1), f"VS/UPLINK/GE/CONNECT/RSP/{MAC}")

    client.reply = reply
    try:
        result = flow.run(cli.as_flow(cli.case_rows()["CONNECT-001"]))
        assert (result["status"] == "PASS") is passes
        assert len(client.sent) == int(passes)
    finally:
        session.close()
