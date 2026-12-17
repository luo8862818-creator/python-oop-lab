import json
from dataclasses import asdict
from pathlib import Path
from time import time

from bedband.report.allure_report import attach, destination, make_result, redact, save, step
from bedband.time_utils import run_id_for, run_start, stamp
from ..config_loader import ROOT
from ..mqtt.matcher import decode
from .ota_view import timeline
from .overview import view


def snapshot(task):
    record = asdict(task)
    for key in ("start", "deadline", "ack_deadline"):
        del record[key]
    if isinstance(task.payload, (bytes, str)):
        raw = task.payload if isinstance(task.payload, bytes) else task.payload.encode()
        record["payload"] = decode(raw)
    return record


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


def feature(key):
    for prefix, title in (("CONNECT", "蓝牙连接"), ("OTA", "固件升级"), ("EFFECT", "配置生效"),
                          ("FLOW", "多步骤流程"), ("GET", "配置查询"), ("SET", "配置修改"),
                          ("O", "升级专项"), ("C", "配置专项"), ("B", "蓝牙与睡眠专项")):
        if key.startswith(prefix):
            return title
    return "网关协议"


def export_report(directory, report, events, bridge=None):
    key = report["case_id"]
    tasks = report.get("tasks", [])
    end = report.get("ended_at")
    if end is None:
        try:
            end = run_start(report["run_id"]).timestamp()
        except (ValueError, KeyError):
            end = time()
    start = report.get("started_at", min((t["started_at"] for t in tasks),
                                         default=end - (report.get("elapsed") or 0)))
    title = report.get("name") or feature(key)
    device = report.get("gateway") or (tasks[0]["topic"].split("/")[-1] if tasks else None)
    if device:
        title = f"{title} · {device}"
    record = make_result("网关", feature(key), key, title,
                         report["status"], report.get("reason", ""), start=start, stop=end,
                         live=report.get("mode") == "LIVE")
    attach(directory, record, "用例结果与断言", report)
    attach(directory, record, "MQTT 收包流水", events)
    if any("/OTA/" in t["topic"] for t in tasks):
        description, rows = timeline(report, events, describe)
        lines = [f"{stamp(row['at'])}  {row['label']}  {row['text']}  {row['note']}" for row in rows]
        attach(directory, record, "升级时间线（上海时间）", "\n".join(lines))
    else:
        overview = view(report, events)
        description = "\n".join(overview[k] for k in ("title", "why", "advice"))
        attach(directory, record, "检查汇总与配置对比", overview)
    attach(directory, record, "判定说明", description)
    for i, observation in enumerate(report.get("observations", []), 1):
        if isinstance(observation, dict):
            if observation.get("internal_id") and report.get("attempts"):
                continue
            name = observation.get("stage") or observation.get("label") or observation.get("action")
            if "packets" in observation:
                name = f"同步 {observation.get('mac')} · {observation['packets']} 包"
            item = step(record, f"观测 {i} · {name or '专项记录'}", observation.get("status", "PASS"))
        else:
            item = step(record, f"观测 {i} · {observation}")
        attach(directory, item, "观测详情", observation)

    replies = {t["internal_id"]: [] for t in tasks}
    for event in events:
        ids = event.get("candidates", [])
        if event["kind"] == "MATCHED" and len(ids) == 1 and ids[0] in replies:
            replies[ids[0]].append(event)
    for i, task in enumerate(tasks, 1):
        start = task["started_at"]
        stop = start + task["elapsed"] if task.get("elapsed") is not None else None
        name = describe(task["payload"], task["topic"], False)
        state = task.get("status", "WAITING")
        item = step(record, f"指令 {i} · {name} · {state}", state, task.get("reason"), start=start, stop=stop)
        attach(directory, item, "下发主题与请求", {"topic": task["topic"], "payload": task["payload"]})
        matched = replies[task["internal_id"]]
        if matched:
            attach(directory, item, "唯一匹配的响应", matched)
        if "/OTA/" in task["topic"]:
            for event in matched:
                at = event["received_at"]
                step(item, ota_summary(event), start=at, stop=at)
    for row in report.get("steps", []):
        start = row.get("started_at")
        stop = start + row["elapsed"] if start is not None and row.get("elapsed") is not None else None
        item = step(record, f"步骤 {row['number']} · {row.get('op', '操作')}", row["status"],
                    row.get("reason"), start=start, stop=stop)
        attach(directory, item, "输入与输出", row)
    for attempt in report.get("attempts", []):
        item = step(record, f"升级判定 · 预期 {attempt.get('expected')} · 实际 {attempt.get('outcome', '未知')}",
                    attempt["status"], attempt.get("reason"))
        attach(directory, item, "任务判定", attempt)
    for check in report.get("checks", []):
        item = step(record, f"检查 {check['field']} {check['op']}", "PASS" if check["passed"] else "FAIL")
        attach(directory, item, "断言详情", check)
    for action in report.get("interventions", []):
        if isinstance(action, str):
            step(record, "模拟操作 · " + action)
        else:
            step(record, "人工操作 · " + action["action"], "PASS" if action["confirmed"] else "UNVERIFIED",
                 start=action.get("prompted_at"), stop=action.get("answered_at"))
    if report.get("restore"):
        step(record, "恢复检查 · " + report["restore"], "FAIL" if report["restore"] == "FAILED" else "PASS")
    return save(directory, record, bridge)


def results_for(path, data):
    folder = path.parent / "allure-results"
    if data.get("allure_run") and not any(folder.glob("*-result.json")):
        candidate = (ROOT / "reports" / data["allure_run"]).resolve()
        if candidate.is_relative_to((ROOT / "reports").resolve()) and candidate.name == "allure-results":
            folder = candidate
    if any(folder.glob("*-result.json")):
        return folder
    # 旧报告只读补导，不向可能属于其他批次的目录追加。
    log = path.with_name("messages.jsonl")
    events = [json.loads(line) for line in log.read_text(encoding="utf8").splitlines() if line] if log.exists() else []
    return export_report(path.parent / "allure-results", redact(data), redact(events))


def pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def write_report(case_id, result, executor, directory=ROOT / "reports"):
    ended = time()
    run_id = run_id_for(ended)
    path = Path(directory) / run_id
    path.mkdir(parents=True, exist_ok=False)
    events = redact(executor.events)
    report = redact(dict(result, case_id=case_id, run_id=run_id, qos=executor.settings.get("qos"),
                         tasks=[snapshot(t) for t in executor.tasks], event_count=len(events)))
    report["ended_at"] = ended
    target, bridge = destination(path / "allure-results", ROOT)
    if bridge and target.is_relative_to(ROOT / "reports"):
        report["allure_run"] = target.relative_to(ROOT / "reports").as_posix()
    summary = pretty(report)
    (path / "report.json").write_text(summary, encoding="utf8")
    with (path / "messages.jsonl").open("w", encoding="utf8") as stream:
        for event in events:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    export_report(target, report, events, bridge)
    return path
