import json

from bedband.config_loader import broadcast_only, sleep_only
from bedband.mqtt.message_collector import Collector
from bedband.report.summary import details, export_report, sync_row
from bedband.report.report_generator import write_report
from bedband.time_utils import run_id_for, run_start, stamp
from bedband.validators.gateway import evaluate
from case_multi import simulation
from conftest import packet


def test_reports(config, tmp_path, capsys):
    bad = config["devices"]["include"][0]
    config["mqtt"]["password"] = "private-value"
    result = evaluate(simulation(config, tmp_path, gap=bad), 100)
    path = write_report(result, config, tmp_path)
    text = capsys.readouterr().out
    data = json.loads(path.read_text(encoding="utf8"))
    task = data["devices"][bad]["sleep_sync"]["tasks"][0]
    for value in (bad, task["taskId"], "缺包=[2]", "UNVERIFIED", "FAIL"):
        assert value in text
    assert task["missing"] == [2]
    assert all("private-value" not in p.read_text(encoding="utf8") for p in tmp_path.rglob("*") if p.is_file())
    assert len(list(tmp_path.glob("*.json"))) == 3
    directory = tmp_path / "allure" / result["run_id"] / "allure-results"
    record, = [json.loads(p.read_text(encoding="utf8")) for p in directory.glob("*-result.json")]
    assert record["status"] == "failed"
    assert {group["name"] for group in record["steps"]} == {f"设备 {mac}" for mac in result["devices"]}
    summary_text = (directory / record["attachments"][0]["source"]).read_text(encoding="utf8")
    assert "缺包序号" in summary_text and "[2]" in summary_text and "同步失败" in summary_text
    assert "床带综合测试" in summary_text and "实时连接数据" in summary_text


def test_disabled(config, tmp_path, capsys):
    config["report"] = dict.fromkeys(config["report"], False)
    report = evaluate(simulation(config, tmp_path))
    assert write_report(report, config, tmp_path) is None
    assert not list(tmp_path.iterdir()) and not capsys.readouterr().out


def test_allure_session_and_tasks(config, tmp_path):
    mac = config["devices"]["include"][0]
    sleep_only(config, mac=mac)
    config["report"].update(json=False, console=False)
    c = Collector(config, tmp_path)
    keys = {k: t for t, k in c.channels.items()}
    c.started_at, c.subscribed_at, c.ended_at = 57590, 57595, 57615
    c.stop_reason = "到时结束"
    p = packet(config, end=False)
    info = dict(action="datasync", mac=mac, usbmac=p["usbmac"],
                start_timestamp=28800000, end_timestamp=32400000, userId="not-in-report")
    cmd = dict(type="cmd", taskId=p["taskId"], data=info)
    c.receive(keys["connect_command"], json.dumps(cmd), 57596)
    c.receive(keys["sleep_sync"], json.dumps(p), 57599)
    c.receive(keys["sleep_sync"], json.dumps(packet(config, 2)), 57601)
    second = packet(config, taskId="dfcaac3e-66a7-47b5-8361-5e95b4eb8857")
    c.receive(keys["sleep_sync"], json.dumps(second), 57609)
    result = evaluate(c, 57616)
    directory = write_report(result, config, tmp_path)
    assert directory.name == "allure-results" and result["status"] == "PASS"
    record, = [json.loads(p.read_text(encoding="utf8")) for p in directory.glob("*-result.json")]
    assert record["status"] == "passed"
    summary_text = (directory / record["attachments"][0]["source"]).read_text(encoding="utf8")
    for expected in ("到时结束", "同步成功", "任务 2", "2 / 2", "3 包", "25.000 秒",
                     "1970-01-01 23:59:59.000 – 1970-01-02 00:00:01.000",
                     "1970-01-01 16:00:00.000 – 1970-01-01 17:00:00.000",
                     stamp(c.started_at), stamp(c.subscribed_at), stamp(c.ended_at)):
        assert expected in summary_text
    assert "not-in-report" not in summary_text and p["syncData"][0] not in summary_text
    c.stop_reason = "手动停止"
    assert evaluate(c)["status"] == "UNVERIFIED"
    interrupted = details(evaluate(c))
    assert "手动停止" in interrupted and "监听已提前停止" in interrupted


def test_allure_filtered_and_empty(config, tmp_path):
    sleep_only(config)
    c = Collector(config, tmp_path)
    key = next(t for t, k in c.channels.items() if k == "sleep_sync")
    other = "C4D10400009A"
    for mac, retained in [(other, False), (other, True), (config["devices"]["exclude"][0], False)]:
        c.receive(key, json.dumps(packet(config, mac=mac)), retained=retained)
    result = evaluate(c)
    assert list(result["outside"]) == [other]
    assert result["outside"][other]["sleep_sync"] == 1
    assert result["channel_messages"]["sleep_sync"] == 3
    summary_text = details(result)
    assert "历史同步 3 条" in summary_text and "设备筛选前已是 0 条" not in summary_text
    assert "目标列表外的设备" in summary_text and other in summary_text and "0 包" in summary_text
    assert "未收到" in summary_text


def test_conflict_and_plain_text(config, tmp_path):
    sleep_only(config)
    c = Collector(config, tmp_path)
    keys = {k: t for t, k in c.channels.items()}
    p = packet(config)
    mac = p["mac"]
    c.receive(keys["sleep_sync"], json.dumps(p))
    c.receive(keys["connect_response"], json.dumps(dict(p, action="datasync", result=0)))
    c.receive(keys["connect_command"], json.dumps(dict(type="cmd", taskId="<script>bad()</script>",
                                                     data=dict(p, action="datasync"))))
    r = evaluate(c)
    assert sync_row(mac, r["devices"][mac])["label"] == "交互异常"
    summary_text = details(r)
    assert "未收到同步包" in summary_text and "失败或异常响应" in summary_text
    directory = tmp_path / "allure-results"
    export_report(directory, r)
    record = json.loads(next(directory.glob("*-result.json")).read_text(encoding="utf8"))
    assert record["attachments"][0]["type"] == "text/plain"
    assert "descriptionHtml" not in record


def test_allure_broadcast_legacy(config, tmp_path):
    broadcast_only(config)
    r = evaluate(Collector(config, tmp_path))
    del r["timing"], r["outside"]
    r["run_id"] = "20261215T053319_742430Z"
    summary_text = details(r)
    assert "2026-12-15 13:33:19.742" in summary_text
    assert "历史报告" in summary_text and "广播 · 设备统计" in summary_text and "同步成功设备" not in summary_text


def test_shanghai_filenames(config, tmp_path, monkeypatch):
    monkeypatch.setattr("bedband.mqtt.message_collector.time.time", lambda: 1797312840.008238)
    broadcast_only(config)
    c = Collector(config, tmp_path)
    c.receive(next(iter(c.channels)), json.dumps(dict(usbmac=config["gateway"]["usbmac"], device=[])))
    path = write_report(evaluate(c), config, tmp_path)
    expected = "2026-12-15_13-34-00.008238"
    assert c.run_id == expected and run_start(expected).timestamp() == c.started_at
    assert run_start(expected + "_Shanghai") == run_start(expected)
    for name in (f"report_{expected}.json", f"mqtt_raw_{expected}.jsonl"):
        assert (tmp_path / name).is_file()
    assert path.name == f"report_{expected}.json"
    assert list((tmp_path / "allure" / expected / "allure-results").glob("*-result.json"))
    assert run_id_for(57600) == "1970-01-02_00-00-00.000000"


def test_empty_sync_guidance(config, tmp_path):
    sleep_only(config)
    c = Collector(config, tmp_path)
    assert "订阅已确认，监听期间" not in details(evaluate(c))
    c.subscribed_at = c.started_at
    summary_text = details(evaluate(c))
    assert "设备筛选前已是 0 条" in summary_text and "无需等到离床" in summary_text
    assert "已成功同步 0 次，要求至少 1 次" in summary_text
