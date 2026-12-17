import json
from dataclasses import asdict
from pathlib import Path
from time import time

from jinja2 import Environment, FileSystemLoader

from bedband.report.html_report import stamp
from bedband.time_utils import run_id_for
from ..config_loader import ROOT
from ..mqtt.matcher import decode


def redact(value):
    if isinstance(value, dict):
        if isinstance(value.get("url"), str) and "?" in value["url"]:
            value = dict(value, url=value["url"].split("?", 1)[0] + "?***")
        return {k: "***" if any(word in k.lower() for word in
                               ("password", "passwd", "pwd", "secret", "token", "username"))
                else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def snapshot(task):
    record = asdict(task)
    for key in ("start", "deadline", "ack_deadline"):
        del record[key]
    if isinstance(task.payload, (bytes, str)):
        raw = task.payload if isinstance(task.payload, bytes) else task.payload.encode()
        record["payload"] = decode(raw)
    return record


def template(name):
    return Environment(loader=FileSystemLoader(Path(__file__).parent), autoescape=True).get_template(name)


def ota_summary(event):
    data = event["payload"] or {}
    kind = event["kind"]
    label = {"MATCHED": "收到", "POST_RESULT_PROGRESS": "终报后继续上报",
             "POST_RESULT_AGAIN": "终报后再次收到结果", "DUPLICATE": "重复报文",
             "AMBIGUOUS": "归属不明", "UNMATCHED": "其他任务", "LATE": "迟到",
             "INVALID_FIELD": "关联字段异常", "RETAINED": "保留消息"}.get(kind, kind)
    parts = [label, f"taskId={data.get('taskId') or '缺失'}"]
    if data.get("mac"):
        parts.append(str(data["mac"]))
    if data.get("msgType") == "result":
        parts.append(f"收到最终响应 result={data.get('result', '缺失')}")
        parts.extend(f"{name} {data[key]}" for key, name in
                     (("downloadPercent", "下载"), ("transferPercent", "传输")) if key in data)
    elif "transferPercent" in data:
        parts.append(f"固件传输 {data['transferPercent']}")
        if data["transferPercent"] == "100%":
            parts.append("传输完成，等待最终响应")
    elif "downloadPercent" in data:
        parts.append(f"固件下载 {data['downloadPercent']}")
        if data["downloadPercent"] == "100%":
            parts.append("仅下载完成，等待传输或终报")
    else:
        parts.append(str(data.get("msgType", "缺少 msgType")))
    return " · ".join(parts)


def describe(payload, topic, received):
    if not isinstance(payload, dict):
        return "无法解析报文"
    parts = []
    if not received:
        parts.append(topic.split("/")[3] if topic.startswith("VS/DOWNLINK/GE/") else topic)
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if data.get("action"):
        parts.append(str(data["action"]).upper())
    if "result" in payload:
        parts.append(f"result = {payload['result']}")
    fields = {"filter_rssi": "RSSI", "env_report_enable": "环境上报", "env_report_interval": "上报周期",
              "target": "目标", "mac": "外设", "downloadPercent": "下载", "transferPercent": "传输"}
    if not received and "/CONFIG/" in topic:
        fields = {k: fields.get(k, k) for k in data if k not in ("action", "taskId", "usbmac")}
    for key, label in fields.items():
        if key in data and not isinstance(data[key], (dict, list)):
            parts.append(f"{label} = {data[key]}")
    return " · ".join(parts) or "查看报文"


def render_html(path, report, events):
    if any("/OTA/" in t["topic"] for t in report["tasks"]) or report["case_id"].startswith("OTA-"):
        from .ota_view import render
        html = render(report, events, pretty, describe, template("ota.html"))
        (path / "report.html").write_text(html, encoding="utf8")
        return
    # 以内部任务编号关联，重复 taskId 和并发回包不能按先后顺序猜测归属。
    replies = {task["internal_id"]: [] for task in report["tasks"]}
    other = []
    for event in events:
        ids = event.get("candidates", [])
        if event["kind"] == "MATCHED" and len(ids) == 1 and ids[0] in replies:
            replies[ids[0]].append(event)
        else:
            other.append(event)
    groups = [(t, replies[t["internal_id"]]) for t in report["tasks"]]
    from .overview import view
    from .ota_view import LABELS
    gateway = next((t["topic"].split("/")[-1] for t in report["tasks"]), None)
    html = template("gateway.html").render(
        r=report, groups=groups, other=other, pretty=pretty, stamp=stamp, describe=describe,
        gateway=gateway, category="网关", status=LABELS.get(report["status"], report["status"]),
        **view(report, events))
    (path / "report.html").write_text(html, encoding="utf8")


def pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def write_report(case_id, result, executor, directory=ROOT / "reports"):
    run_id = run_id_for(time())
    path = Path(directory) / run_id
    path.mkdir(parents=True, exist_ok=False)
    events = redact(executor.events)
    report = redact(dict(result, case_id=case_id, run_id=run_id, qos=executor.settings.get("qos"),
                         tasks=[snapshot(t) for t in executor.tasks], event_count=len(events)))
    summary = pretty(report)
    (path / "report.json").write_text(summary, encoding="utf8")
    with (path / "messages.jsonl").open("w", encoding="utf8") as stream:
        for event in events:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    render_html(path, report, events)
    return path
