import json

from gateway.protocol.config import run_get
from gateway.report.report_generator import write_report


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
