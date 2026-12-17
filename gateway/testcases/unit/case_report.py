import json

from gateway.protocol.config import run_get
from gateway.report.report_generator import write_report


def test_duplicate_ota_explained_once(tmp_path):
    from gateway.report.report_generator import render_html
    payload = dict(taskId="shared-id", target="SM02", device=[{"mac":"AABBCCDDEEFF"}])
    tasks = [dict(internal_id=k, topic="VS/DOWNLINK/GE/OTA/G", payload=payload,
                  submitted=True, started_at=at) for k, at in [("a", 1), ("b", 2)]]
    events = [dict(candidates=["a"], topic="VS/UPLINK/GE/OTA/RSP/G", kind="MATCHED",
                   received_at=2, payload=dict(msgType="progress", transferPercent="30%")),
              dict(candidates=["a","b"], topic="VS/UPLINK/GE/OTA/RSP/G", kind="AMBIGUOUS",
                   received_at=5, payload=dict(msgType="result", result="0"))]
    render_html(tmp_path, dict(case_id="OTA-004", status="UNVERIFIED", run_id="2026-12-17",
                               mode="LIVE", tasks=tasks), events)
    page = (tmp_path / "report.html").read_text(encoding="utf8")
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
    for file in path.iterdir():
        text = file.read_text(encoding="utf8")
        for secret in ("sample-user", "sample-password", "sample-wifi", "broken-secret"):
            assert secret not in text
    report = json.loads((path / "report.json").read_text(encoding="utf8"))
    events = [json.loads(line) for line in (path / "messages.jsonl").read_text(encoding="utf8").splitlines()]
    assert report["case_id"] == "GW-REPORT-001"
    assert report["tasks"][0]["final"]["taskId"] == report["request"]["payload"]["taskId"]
    assert report["tasks"][0]["elapsed"] == 0
    assert [e["kind"] for e in events] == ["MALFORMED", "MATCHED"]
    assert "<script>" not in (path / "report.html").read_text(encoding="utf8")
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
    from gateway.report.report_generator import render_html

    tasks = [dict(internal_id=k, topic="VS/DOWNLINK/GE/CONFIG/AB", payload={"taskId": k},
                  submitted=True, started_at=100) for k in ("a", "b")]
    events = [dict(candidates=[k], topic="reply", kind="MATCHED", received_at=101,
                   payload={"filter_rssi": value}) for k, value in [("b", 75), ("a", 90)]]
    render_html(tmp_path, dict(case_id="T", status="PASS", run_id="2026-12-16", tasks=tasks), events)
    page = (tmp_path / "report.html").read_text(encoding="utf8")
    assert page.index("RSSI = 90") < page.index("RSSI = 75")
    assert page.count(">发送<") == page.count(">收到<") == 2
    assert "internal_id" not in page and "步骤记录" not in page
