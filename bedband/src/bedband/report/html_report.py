"""离线单文件报告。所有设备字段都经模板自动转义，不嵌入原始 MQTT 载荷。"""
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from ..time_utils import SHANGHAI, run_start

STATUS = {"FAIL": "未通过", "PASS": "通过", "UNVERIFIED": "未验证", "DISABLED": "未启用"}
COLOR = {"FAIL": "bad", "PASS": "good", "UNVERIFIED": "warn", "DISABLED": "quiet"}


def stamp(value, short=False):
    if value is None:
        return "—"
    dt = datetime.fromtimestamp(value, SHANGHAI)
    return dt.strftime("%H:%M:%S.%f" if short else "%Y-%m-%d %H:%M:%S.%f")[:-3]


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
            label, color = "响应异常", "bad"
        elif events:
            label, color = "未回包", "warn"
        else:
            label, color = "未收到", "quiet"
    elif failed or pending or sync["status"] != "PASS":
        if sync["completed"]:
            label, color = ("交互异常" if failed else "部分完成"), "warn"
        elif any(t.get("connection_failed") for t in tasks):
            label, color = "连接失败", "bad"
        elif sync["status"] == "UNVERIFIED":
            label, color = "未完成", "warn"
        else:
            label, color = "同步失败", "bad"
    else:
        label, color = "同步成功", "good"
    first = min((t["started_at"] for t in tasks), default=None)
    last = max((t["last_at"] for t in tasks), default=None)
    return dict(mac=mac, sync=sync, label=label, color=color, first=first, last=last,
                records=sum(t["items"] for t in tasks), by_id=by_id,
                live=device["connected_data"]["count"], pending=pending,
                failed_response=failed,
                commands=sum(len(e["commands"]) for e in events),
                responses=sum(len(e["responses"]) for e in events))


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
        passed = sum(r["color"] == "good" for r in rows)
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


def render_html(result):
    env = Environment(loader=FileSystemLoader(Path(__file__).parent), autoescape=True,
                      undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    env.globals.update(stamp=stamp, period=period, duration=duration, response=response,
                       requested=requested, status=STATUS, color=COLOR)
    timing = timing_for(result)
    active = {k for k in ("sleep_sync", "broadcast", "connected_data", "lifecycle")
              if any(d[k]["status"] != "DISABLED" for d in result["devices"].values())}
    sync = "sleep_sync" in active
    title = ("床带综合测试" if len(active) > 1 else "睡眠数据同步" if sync else
             "床带广播测试" if "broadcast" in active else "床带连接测试")
    rows = [sync_row(mac, d) for mac, d in result["devices"].items()] if sync else []
    passed = sum(r["color"] == "good" for r in rows)
    max_packets = max([1] + [r["sync"]["packets"] for r in rows])
    no_sync_messages = (active == {"sleep_sync"} and timing["subscribed_at"] is not None
                        and result["messages"] == 0)
    missing_transitions = sum("未观察到在床与离床切换" in d["broadcast"]["errors"]
                              for d in result["devices"].values())
    return env.get_template("report.html.j2").render(
        overview=overview(result, active, rows, timing),
        result=result, title=title, timing=timing, active=active, rows=rows, passed=passed,
        no_sync_messages=no_sync_messages, missing_transitions=missing_transitions,
        max_packets=max_packets, device_count=len(result["devices"]),
        packets=sum(r["sync"]["packets"] for r in rows), records=sum(r["records"] for r in rows),
        outside=result.get("outside", {}))


def write_html(result, path):
    target = Path(path)
    target.write_text(render_html(result), encoding="utf-8")
    return target
