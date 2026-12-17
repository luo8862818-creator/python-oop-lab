import json
from pathlib import Path

from ..config_loader import ROOT
from ..time_utils import stamp
from .allure_report import destination
from .summary import export_report


def console_text(result):
    devices = result["devices"]
    lines = ["================ 床带自动化测试报告 ================",
             f"网关 {result['gateway']}  目标 {len(devices)}  排除 {len(result['excluded'])}  "
             f"原始消息 {result['messages']}  网络中断 {len(result['interruptions'])}"]
    if result.get("timing"):
        timing = result["timing"]
        lines.append(f"测试开始 {stamp(timing['started_at'])}  测试结束 {stamp(timing['ended_at'])}  "
                     f"{timing['stop_reason'] or ''}  上海时间 UTC+8")
    for mac, counts in result.get("outside", {}).items():
        lines.append(f"非目标设备 {mac}  同步 {counts['sleep_sync']} 包，不计入验收")
    if any("connection_events" in d for d in devices.values()):
        lines.append("\n连接记录（按设备及 taskId 匹配，实时数据按设备统计）")
        for mac, device in devices.items():
            events = device["connection_events"]
            lines.append(f"{mac}  连接指令 {sum(len(e['commands']) for e in events)} 条  "
                         f"网关响应 {sum(len(e['responses']) for e in events)} 条  "
                         f"实时数据 {device['connected_data']['count']} 条  "
                         f"睡眠同步 {device['sleep_sync']['packets']} 包")
            for event in events:
                if request := event.get("local_request"):
                    state = "已提交" if request["submitted"] else request.get("error", "提交中断")
                    lines.append(f"  回车请求 {stamp(request['start_ms'] / 1000)} → "
                                 f"{stamp(request['end_ms'] / 1000)}  {state}")
                results = [r["result"] for r in event["responses"]]
                text = (f"  {event['action']} taskId={event['taskId']} 下发={len(event['commands'])} "
                        f"响应结果={results or '未观察到'}")
                if event["action"] == "datasync":
                    text += (f" 同步包={event.get('packets', 0)} 记录={event.get('items', 0)} "
                             f"{event.get('sync_status', '未观察到同步包')}")
                lines.append(text)
    for channel, title in (("broadcast", "广播"), ("connected_data", "连接数据")):
        if all(device[channel]["status"] == "DISABLED" for device in devices.values()):
            continue
        lines.append(f"\n{title}    设备             条数   最大间隔(s)   平均间隔(s)   结果")
        for mac, device in devices.items():
            part = device[channel]
            gaps = ["—" if part[k] is None else f"{part[k]:.3f}" for k in ("max_gap", "mean_gap")]
            lines.append(f"{mac}  {part['count']:>7}   {gaps[0]:>10}   {gaps[1]:>10}   {part['status']}")
            if part["reason"]:
                lines.append(f"  {part['reason']}")
    if any(d["sleep_sync"]["status"] != "DISABLED" for d in devices.values()):
        lines.extend(_sync_lines(result))
    if any(d["lifecycle"]["status"] != "DISABLED" for d in devices.values()):
        lines.extend(_lifecycle_lines(result))
    lines.append("\n异常汇总")
    for entry in result["failures"] + result["interruptions"]:
        lines.append(f"{entry.get('mac', '')} {entry.get('channel', '')} {entry['reason']}")
    lines.append("\n各设备必测项 " + "  ".join(f"{mac} {d['status']}" for mac, d in devices.items()))
    lines.append(f"必测项最终结果 {result['status']}")
    return "\n".join(lines)


def _sync_lines(result):
    devices = result["devices"]
    lines = ["\n睡眠同步    设备  完成/任务数  收包  缺包  缺帧  结果"]
    for mac, device in devices.items():
        s = device["sleep_sync"]
        missing_frames = s.get("missing_frames")
        lines.append(f"{mac}  {s['completed']}/{len(s['tasks'])}  {s['packets']}  "
                     f"{s['missing_count']}  {missing_frames if missing_frames is not None else '—'}  {s['status']}")
        for t in s["tasks"]:
            lines.append(f"  taskId={t['taskId']}  收包 {stamp(t['started_at'])} → {stamp(t['last_at'])}  "
                         f"{t['packets']} 包  "
                         f"记录={t['items']}  缺包={t['missing']}  重复={t['duplicates']}  "
                         f"乱序={t['backwards']}  结束包位置={t['end_positions']}  {t['status']}")
            if history := t.get("history"):
                detail = f"    MQTT {t['mqtt_status']}，历史帧 {history['status']}"
                if "actual" in history:
                    expected = history["expected"]
                    declared = f"期望 {expected} 条" if expected is not None else "结束帧未声明数量"
                    detail += f"，有效帧{declared}，实际 {history['actual']} 条"
                lines.append(detail)
    lines.append(f"跨设备同步任务重叠 {len(result['overlaps'])} 对（不能据此推定 BLE 并发连接）")
    return lines


def _lifecycle_lines(result):
    devices = result["devices"]
    lines = [f"\n休眠检测 ({result['lifecycle_mode']})  时间为 Unix 秒，UNVERIFIED 表示未验证"]
    for mac, device in devices.items():
        l = device["lifecycle"]
        lines.append(f"{mac}  首次离床={l['first_leave_at']}  通知={l['notices']}  {l['status']}")
        for ep in l["episodes"]:
            lines.append(f"  {ep['channel']}  持续离床={ep['continuous_leave_at']}  "
                         f"预计到时={ep['due_at']}  通知时序={ep['timing']}  "
                         f"广播停止={ep['broadcast_stopped']}  进一步休眠={ep['further_sleep']}")
    return lines


def write_report(result, config, directory=None):
    options = config["report"]
    if options["console"]:
        print(console_text(result))
    path = Path(directory) if directory else ROOT / "reports"
    path.mkdir(parents=True, exist_ok=True)

    def save(prefix, obj):
        target = path / f"{prefix}_{result['run_id']}.json"
        target.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
        return target

    if options["save_device_statistics"]:
        save("devices", result["devices"])
    if options["save_failure_details"]:
        save("failures", result["failures"])
    json_path = save("report", result) if options["json"] else None
    if options["allure"]:
        directory, bridge = destination(path / "allure" / result["run_id"] / "allure-results", ROOT)
        export_report(directory, result, bridge)
        if options["console"]:
            print(f"Allure 结果 {directory}")
        return json_path or directory
    return json_path
