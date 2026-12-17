import json

from gateway.protocol.config import run_get
from gateway.report.report_generator import export_report, write_report


def test_duplicate_ota_explained_once(tmp_path):
    payload = dict(taskId="shared-id", target="SM02", device=[{"mac":"AABBCCDDEEFF"}])
    tasks = [dict(internal_id=k, topic="VS/DOWNLINK/GE/OTA/G", payload=payload,
                  submitted=True, started_at=at) for k, at in [("a", 1), ("b", 2)]]
    events = [dict(candidates=["a"], topic="VS/UPLINK/GE/OTA/RSP/G", kind="MATCHED",
                   received_at=2, payload=dict(msgType="progress", transferPercent="30%")),
              dict(candidates=["a","b"], topic="VS/UPLINK/GE/OTA/RSP/G", kind="AMBIGUOUS",
                   received_at=5, payload=dict(msgType="result", result="0"))]
    export_report(tmp_path, dict(case_id="OTA-004", status="UNVERIFIED", run_id="2026-12-17",
                               mode="LIVE", tasks=tasks), events)
    record, = [json.loads(p.read_text(encoding="utf8")) for p in tmp_path.glob("*-result.json")]
    page = "\n".join((tmp_path / a["source"]).read_text(encoding="utf8")
                     for a in record["attachments"] if a["type"] == "text/plain")
    assert "无法确定是哪次升级失败" in page and "3.00 秒后" in page
    assert page.index("固件传输 30%") < page.index("复用首次任务号")
    assert page.count("网关返回失败 · result=0") == 1


def test_connection_summary_separates_timeout_from_rejection():
    from gateway.report.overview import view
    tasks = [dict(payload={"data":{"action":"bcgstart" if i<10 else "bcgstop"}},
                  submitted=True, status="TIMEOUT") for i in range(11)]
    tasks[0].update(status="RECEIVED", final={"result":1})
    data = view(dict(tasks=tasks,case_id="B01",status="FAIL"), [])
    assert "1 次返回成功，9 次超时" in data["title"]
    assert "未执行最后的重新连接" in data["why"]


def test_rejected_setting_is_not_a_failed_test():
    from gateway.report.overview import view
    tasks = [dict(payload={"action":"set","filter_rssi":101}, submitted=True,
                  status="RECEIVED", final={"result":0})]
    report = dict(tasks=tasks,case_id="SET-005",status="PASS",original={"filter_rssi":80},
                  readback={"filter_rssi":80},restore="VERIFIED")
    data = view(report, [])
    assert "拒绝" in data["title"] and "因此测试通过" in data["why"]
    report["restore"] = "FAILED"
    assert "尚未确认恢复" in view(report, [])["title"]


def test_report(tmp_path, executor, client, sample):
    def reply(req):
        client.receive(b'{"password":"broken-secret"', client.subs[0])
        client.receive(dict(sample, **req, version="<script>"), client.subs[0])
    client.reply = reply
    result = run_get(executor, sample["usbmac"], 2)
    path = write_report("GW-REPORT-001", result, executor, tmp_path)
    for file in path.rglob("*"):
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf8")
        for secret in ("sample-user", "sample-password", "sample-wifi", "broken-secret"):
            assert secret not in text
    report = json.loads((path / "report.json").read_text(encoding="utf8"))
    events = [json.loads(line) for line in (path / "messages.jsonl").read_text(encoding="utf8").splitlines()]
    assert report["case_id"] == "GW-REPORT-001"
    assert report["tasks"][0]["final"]["taskId"] == report["request"]["payload"]["taskId"]
    assert report["tasks"][0]["elapsed"] == 0
    assert [e["kind"] for e in events] == ["MALFORMED", "MATCHED"]
    folder = path / "allure-results"
    record, = [json.loads(p.read_text(encoding="utf8")) for p in folder.glob("*-result.json")]
    assert record["status"] == "passed" and "descriptionHtml" not in record
    assert all((folder / item["source"]).is_file() for item in record["attachments"])
    assert executor.tasks[0].final["wifi_server"]["password"] == "sample-wifi"


def test_failed_connection_report(tmp_path, client, executor, sample):
    client.conn = None
    result = run_get(executor, sample["usbmac"], 2)
    path = write_report("GW-CONNECT", result, executor, tmp_path)
    report = json.loads((path / "report.json").read_text(encoding="utf8"))
    assert report["status"] == "ERROR" and not report["tasks"]
    assert report["request"]["payload"]["action"] == "get"
    assert not (path / "messages.jsonl").read_bytes()


def test_effect_intervals_and_partial_write():
    from gateway.report.overview import view
    report = dict(case_id="EFFECT-003", status="PASS", tasks=[],
                  observations=[dict(label="周期", count=3, intervals_seconds=[4.9, 5.1])])
    assert view(report, [])["tables"][0][2][0][-1] == "5.000 秒"
    report.update(case_id="SET-017", status="UNVERIFIED", original=dict(filter_rssi=90, net_log_level=2),
                  readback=dict(filter_rssi=70, net_log_level=2),
                  tasks=[dict(submitted=True, payload=dict(action="set", filter_rssi=70, net_log_level=9),
                              status="RECEIVED", final=dict(result=0))])
    assert "返回失败" in view(report, [])["title"]


def test_simple_report_pairs_interleaved_replies(tmp_path):

    tasks = [dict(internal_id=k, topic="VS/DOWNLINK/GE/CONFIG/AB", payload={"taskId": k},
                  submitted=True, started_at=100) for k in ("a", "b")]
    events = [dict(candidates=[k], topic="reply", kind="MATCHED", received_at=101,
                   payload={"filter_rssi": value}) for k, value in [("b", 75), ("a", 90)]]
    export_report(tmp_path, dict(case_id="T", status="PASS", run_id="2026-12-16", tasks=tasks), events)
    record, = [json.loads(p.read_text(encoding="utf8")) for p in tmp_path.glob("*-result.json")]
    replies = [json.loads((tmp_path / s["attachments"][1]["source"]).read_text(encoding="utf8"))
               for s in record["steps"]]
    assert [row[0]["payload"]["filter_rssi"] for row in replies] == [90, 75]


def test_statuses_and_redaction(tmp_path):
    from bedband.report.allure_report import make_result, redact
    for status, expected in (("PASS", "passed"), ("FAIL", "failed"), ("TIMEOUT", "failed"),
                             ("ERROR", "broken"), ("BLOCKED", "skipped"), ("UNVERIFIED", "skipped")):
        record = make_result("网关", "配置", "C01", "周期", status)
        assert record.status == expected and record.statusDetails.message == status
    clean = redact({"values": [{"Authorization": "private-auth", "password": "private-pwd"}],
                    "url": "https://user:private-key@host/a.bin?signature=private-url",
                    "reason": "token=private-token"})
    assert "private" not in json.dumps(clean)


def test_legacy_live_report_is_imported_once(tmp_path):
    from gateway.report.report_generator import results_for
    data = dict(case_id="C04", status="UNVERIFIED", tasks=[], mode="LIVE", run_id="legacy")
    path = tmp_path / "report.json"
    path.write_text(json.dumps(data), encoding="utf8")
    folder = results_for(path, data)
    assert results_for(path, data) == folder
    assert len(list(folder.glob("*-result.json"))) == 1
    assert json.loads(path.read_text(encoding="utf8")) == data


def test_pytest_result_mapping_preserves_offline_assertions(tmp_path):
    from bedband.report.allure_report import make_result
    from bedband.report.pytest_plugin import ReportBridge
    from allure_commons.model2 import TestResult
    bridge = ReportBridge(tmp_path)
    for live, status, pytest_status, expected in (
            (False, "FAIL", "passed", "passed"), (True, "ERROR", "failed", "broken"),
            (True, "PASS", "broken", "broken"), (True, "UNVERIFIED", "skipped", "skipped")):
        record = make_result("网关", "配置", "C01", "周期", status, live=live)
        bridge.pending = record
        result = TestResult(status=pytest_status)
        bridge.report_result(result)
        assert result.status == expected and bridge.pending is None
        assert result.name == "C01 · 周期"
    assert not list(tmp_path.iterdir())
