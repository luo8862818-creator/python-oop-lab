"""数字菜单始终用替身执行，避免接触实机。"""
import pytest

from gateway import menu


@pytest.mark.parametrize("keys,expected", [
    ("9 x 1", ["--live", "--case", "GET-001"]),
    ("2 1", ["--live", "--case", "SET-001", "--set"]),
    ("3 3 4 1", ["--live", "--case", "EFFECT-004", "--set", "--reboot"]),
    ("3 4 1 1", ["--live", "--case", "CONNECT-001", "--allow-command", "CONNECT"]),
    ("3 6 1 1", ["--live", "--case", "OTA-001", "--ota"]),
    ("4", None),
    ("5", None),
    ("2 0", None), ("3 6 1 0", None), ("3 0", None), ("3 2 0 0", None),
])
def test_menu(monkeypatch, tmp_path, keys, expected):
    answers = iter(keys.split() + ["0"])
    calls = []
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(menu, "ROOT", tmp_path)
    monkeypatch.setattr(menu, "load_config", lambda: {"gateway": {"usbmac": "AABBCCDDEEFF"}})
    monkeypatch.setattr(menu.cli, "main", calls.append)
    assert menu.run() == 0
    assert calls == ([expected] if expected else [])


def test_returns_home_and_reads_new_report(monkeypatch, tmp_path, capsys):
    answers = iter(["1", "", "5", "0", "0"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(menu, "ROOT", tmp_path)
    monkeypatch.setattr(menu, "load_config", lambda: {"gateway": {"usbmac": "AABBCCDDEEFF"}})

    def query(args):
        path = tmp_path / "reports/live/2026-12-16_21-19-46"
        path.mkdir(parents=True)
        (path / "allure-results").mkdir()
        (path / "allure-results" / "a-result.json").write_text("{}", encoding="utf8")
        (path / "report.json").write_text(
            '{"case_id":"GET-001","status":"PASS","mode":"LIVE","tasks":[{"final":{"filter_rssi":90}}]}',
            encoding="utf8")
        return 0

    monkeypatch.setattr(menu.cli, "main", query)
    assert menu.run() == 0
    output = capsys.readouterr().out
    assert "实机结果  通过" in output and "离线" not in output and "2026-12-16_21-19-46" in output


def test_new_yaml_without_fixed_id(monkeypatch):
    row = dict(id="MY-101", name="新增查询", template="config_get")
    answers = iter(["1", "1"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert menu.select_case({"MY-101": ("yaml", row)}) == "MY-101"
    assert menu.live_args("MY-101", "yaml", row, {"gateway": {"usbmac": "AABBCCDDEEFF"}}) == [
        "--live", "--case", "MY-101"]
    assert menu.live_mode("yaml", dict(row, override={"action": "set"})) is None
    assert menu.live_mode("yaml", dict(row, template="connect_sm02")) == "CONNECT"
    assert menu.live_mode("workflow", {"steps": [{"publish": {"template": "config_get"}}]}) == "GET"
    assert menu.live_mode("workflow", {"steps": [{"publish": {"template": "SM02"}}]}) is None


def test_compact_set(monkeypatch, client, settings, sample, capsys):
    from case_config_set import Device, MAC, ROWS
    from gateway.config_set import ConfigSet
    from gateway.console import Console
    from gateway.mqtt.session import MqttSession

    monkeypatch.setenv("GATEWAY_COMPACT", "1")
    Device(client, sample)
    session = MqttSession(settings, factory=lambda _: client, notify=Console())
    try:
        result = ConfigSet(session, ROWS["SET-001"], MAC, 2).run()
    finally:
        session.close()
    assert result["restore"] == "VERIFIED"
    output = capsys.readouterr().out
    assert output.count("发送  ") == output.count("收到  ") == 5
    assert "RSSI = 75" in output and "RSSI = 90" in output
    assert "内部任务编号" not in output and "taskId" not in output and "sample-password" not in output


def test_latest_live_only(monkeypatch, tmp_path):
    monkeypatch.setattr(menu, "ROOT", tmp_path)
    opened = []
    monkeypatch.setattr(menu, "serve", opened.append)
    for stamp, mode in [("01", "LIVE"), ("02", "LIVE"), ("03", "OFFLINE")]:
        path = tmp_path / "reports/live" / stamp
        path.mkdir(parents=True)
        (path / "report.json").write_text('{"mode":"' + mode + '"}', encoding="utf8")
        (path / "allure-results").mkdir()
        (path / "allure-results" / "a-result.json").write_text("{}", encoding="utf8")
    menu.show_reports(latest=True)
    assert opened == [tmp_path / "reports/live/02/allure-results"]
