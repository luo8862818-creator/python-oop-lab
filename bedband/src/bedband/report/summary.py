"""床带采集摘要，同时用于历史 JSON 补导。"""
from ..time_utils import run_start, stamp
from .allure_report import attach, make_result, save, step


def period(start, end):
    if start is None or end is None:
        return "—"
    same_day = stamp(start)[:10] == stamp(end)[:10]
    return f"{stamp(start, same_day)} – {stamp(end, same_day)}"


def requested(event):
    ranges = []
    for pair in event.get("requested_ranges", []):
        a, b = pair["start_ms"], pair["end_ms"]
        if a is None and b is None:
            continue
        if type(a) is not int or type(b) is not int or not 0 < a <= b < 253402272000000:
            ranges.append("时间字段异常")
        else:
            ranges.append(f"{stamp(a / 1000)} – {stamp(b / 1000)}")
    return " / ".join(ranges) or "未记录"


def duration(seconds):
    if seconds is None or seconds < 0:
        return "—"
    minutes, ms = divmod(round(seconds * 1000), 60000)
    return (f"{minutes} 分 " if minutes else "") + f"{ms / 1000:.3f} 秒"


def response(value):
    if type(value) is int and value in (0, 1):
        return "成功" if value else "失败"
    return "结果异常"


def timing_for(result):
    if "timing" in result:
        return result["timing"]
    start = run_start(result["run_id"])
    return dict(started_at=start.timestamp(), ended_at=result["evaluated_at"], subscribed_at=None,
                stop_reason="未记录（旧版）", planned_seconds=None)


def sync_row(mac, device):
    sync = device["sleep_sync"]
    tasks = sync["tasks"]
    events = [e for e in device.get("connection_events", []) if e["action"] == "datasync"]
    by_id = {e["taskId"]: e for e in events if isinstance(e["taskId"], str) and e["taskId"]}
    failed = any(response(r["result"]) != "成功" for e in events for r in e["responses"])
    pending = [e for e in events if not e.get("packets")]
    if not tasks:
        if failed:
            label = "响应异常"
        elif events:
            label = "未回包"
        else:
            label = "未收到"
    elif failed or pending or sync["status"] != "PASS":
        if sync["completed"]:
            label = "交互异常" if failed else "部分完成"
        elif any(t.get("connection_failed") for t in tasks):
            label = "连接失败"
        elif sync["status"] == "UNVERIFIED":
            label = "未完成"
        else:
            label = "同步失败"
    else:
        label = "同步成功"
    return dict(mac=mac, sync=sync, label=label, passed=label == "同步成功",
                by_id=by_id, pending=pending, failed_response=failed)


def overview(result, active, rows, timing):
    devices = result["devices"]
    problems = [*result.get("failures", []), *result.get("interruptions", [])]
    reasons = list(dict.fromkeys(
        (str(p.get("mac") or "本轮") + " · " + str(p.get("reason", "未记录原因")))
        for p in problems))
    count = len(devices)
    interrupted = timing.get("stop_reason") == "手动停止" or result.get("interruptions")
    if rows:
        received = sum(bool(r["sync"]["packets"]) for r in rows)
        passed = sum(r["passed"] for r in rows)
        headline = f"{count} 台目标床带中，{received} 台收到同步数据，{passed} 台同步检查通过"
    else:
        passed = sum(all(d[k]["status"] == "PASS" for k in active) for d in devices.values()) if active else 0
        headline = f"{count} 台目标床带中，{passed} 台通过已启用的设备检查"
    if interrupted:
        advice = "本轮监听有中断。先核对停止时间和网络状态，再完整采集一次，避免把未采集的数据当作设备丢包。"
    elif result["status"] == "PASS":
        advice = "本次已启用的检查通过。保留本轮记录，并核对目标设备和采集时间是否符合测试安排。"
    elif rows and any(t.get("missing_count") or t.get("duplicates") for r in rows for t in r["sync"]["tasks"]):
        advice = "在下方展开异常任务，按任务号检查缺失或重复的包序号，再用相同时间范围复测。"
    elif rows and received < count:
        advice = "先核对未收到数据的设备地址、同步请求和请求时间范围，再检查连接响应及设备是否有历史数据。"
    elif rows:
        advice = "展开未通过的任务，分别检查数据包顺序、结束标记和历史帧内容。收到数据不代表同步完整。"
    elif "broadcast" in active:
        advice = "核对设备地址及广播过滤条件，确认广播是否持续上报，并按用例完成在床、离床操作。"
    else:
        advice = "检查目标设备连接响应和实时数据上报，按设备核对异常记录。"
    return headline, reasons[:3], advice


def details(result):
    timing = timing_for(result)
    devices = result["devices"]
    active = {k for k in ("sleep_sync", "broadcast", "connected_data", "lifecycle")
              if any(d[k]["status"] != "DISABLED" for d in devices.values())}
    sync = "sleep_sync" in active
    title = ("床带综合测试" if len(active) > 1 else "睡眠数据同步" if sync else
             "床带广播测试" if "broadcast" in active else "床带连接测试")
    rows = [sync_row(mac, d) for mac, d in devices.items()] if sync else []
    headline, reasons, advice = overview(result, active, rows, timing)
    lines = [title, headline, *reasons, advice, "网关 " + result["gateway"],
             f"开始 {stamp(timing['started_at'])}  订阅 {stamp(timing['subscribed_at'])}  "
             f"结束 {stamp(timing['ended_at'])}  {timing['stop_reason']}",
             "采集时长 " + duration(timing["ended_at"] - timing["started_at"])]
    if "timing" not in result:
        lines.append("历史报告")
    if timing.get("stop_reason") == "手动停止":
        lines.append("监听已提前停止")
    if result.get("sleep_trigger") == "enter":
        lines.append("回车下发历史同步")
    if "broadcast" in active:
        lines.append("广播 · 设备统计")
        if any("未观察到在床与离床切换" in d["broadcast"]["errors"] for d in devices.values()):
            lines.append("未知状态不算离床")
    if "connected_data" in active:
        lines.append("实时连接数据")
    if result.get("outside"):
        lines.append("目标列表外的设备 " + "、".join(result["outside"]))
    if sync:
        lines.append(f"历史同步 {result.get('channel_messages', {}).get('sleep_sync', '未记录')} 条")
        if timing["subscribed_at"] is not None and not result["messages"]:
            lines.append("订阅已确认，监听期间设备筛选前已是 0 条。核对触发方式，回车下发无需等到离床。")
    for row in rows:
        part = row["sync"]
        lines.append(f"{row['mac']} {row['label']} 任务 {len(part['tasks'])} 完成 {part['completed']} / "
                     f"{len(part['tasks'])}，{part['packets']} 包，缺包 {part['missing_count']}，"
                     f"缺帧 {part.get('missing_frames') if part.get('missing_frames') is not None else '—'}")
        if row["failed_response"]:
            lines.append("存在失败或异常响应")
        for event in row["pending"]:
            lines.append(f"{event['taskId']} 未收到同步包")
        for task in part["tasks"]:
            event = row["by_id"].get(task["taskId"], {})
            lines.append(f"taskId={task['taskId']} 收包 {period(task['started_at'], task['last_at'])} "
                         f"请求区间 {requested(event)} 缺包序号 {task['missing']}")
            if "mqtt_status" in task:
                lines.append("MQTT 包校验 " + task["mqtt_status"])
            history = task.get("history", {})
            if history.get("status") not in (None, "DISABLED"):
                lines.append("历史帧校验 " + history["status"])
                if "actual" in history:
                    lines.append(f"期望 {history['expected']} 条，实际 {history['actual']} 条")
        lines.extend(f"{row['mac']} {error}" for error in part["errors"])
    return "\n".join(lines)


def export_report(directory, result, bridge=None):
    summary = details(result)
    title = summary.splitlines()[0]
    timing = timing_for(result)
    why = "，".join(str(f["reason"]) for f in result.get("failures", [])[:3])
    record = make_result("床带", title, title, result["gateway"], result["status"],
                         why or timing.get("stop_reason") or "", start=timing["started_at"], stop=timing["ended_at"])
    attach(directory, record, "采集摘要（上海时间）", summary)
    attach(directory, record, "采集信息与跨设备交叠", {k: v for k, v in result.items() if k != "devices"})
    for mac, device in result["devices"].items():
        group = step(record, f"设备 {mac}", device["status"])
        if device.get("connection_events"):
            attach(directory, group, "指令、响应与请求区间", device["connection_events"])
        for key, name in (("broadcast", "广播"), ("connected_data", "实时连接数据"),
                          ("sleep_sync", "睡眠同步"), ("lifecycle", "休眠时序")):
            part = device[key]
            if part["status"] == "DISABLED":
                continue
            item = step(group, name, part["status"], "，".join(part.get("errors", [])))
            attach(directory, item, "统计与判定", {k: v for k, v in part.items() if k != "tasks"})
            for task in part.get("tasks", []):
                check = step(item, f"任务 {task['taskId']} · {task['packets']} 包", task["status"],
                             "，".join(task["errors"]), start=task["started_at"], stop=task["last_at"])
                attach(directory, check, "包序、尾包与历史帧检查", task)
                if "mqtt_status" in task:
                    step(check, "MQTT 包校验", task["mqtt_status"])
                if task.get("history", {}).get("status") not in (None, "DISABLED"):
                    step(check, "历史帧校验", task["history"]["status"])
    return save(directory, record, bridge)
