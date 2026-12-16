from itertools import combinations
import time

from .lifecycle_validator import validate_lifecycle
from .stream_validator import validate_stream
from .sync_validator import validate_sync


def connection_events(streams, sync, request=None):
    """按设备和指令任务关联响应。实时波形没有 taskId，单独统计。"""
    events = {}
    for channel in ("connect_command", "connect_response"):
        for row in streams[channel]:
            task, action = row["taskId"], row["item"].get("action")
            if not isinstance(task, str) or not task.strip() or not isinstance(action, str):
                key = row["message_id"]
            else:
                key = (task, action)
            event = events.setdefault(key, dict(taskId=task, action=action, commands=[], responses=[]))
            if channel == "connect_command":
                event["commands"].append(row["received_at"])
                if action == "datasync":
                    event.setdefault("requested_ranges", []).append({
                        "start_ms": row["item"].get("start_timestamp"),
                        "end_ms": row["item"].get("end_timestamp"),
                    })
            else:
                event["responses"].append(dict(at=row["received_at"], result=row["item"].get("result")))
    for task in sync["tasks"]:
        if task["taskId"]:
            key = (task["taskId"], "datasync")
            event = events.setdefault(key, dict(taskId=key[0], action=key[1], commands=[], responses=[]))
            event.update(packets=task["packets"], items=task["items"], sync_status=task["status"])
    if request:
        key = (request["taskId"], "datasync")
        event = events.setdefault(key, dict(taskId=key[0], action=key[1], commands=[], responses=[]))
        event["local_request"] = request
        event["requested_ranges"] = [dict(start_ms=request["start_ms"], end_ms=request["end_ms"])]
        # 同一主题可能回送自己的消息。提交时间与回送时间分开，避免算成两次下发。
        event["echoes"] = event["commands"]
        event["commands"] = [request["end_ms"] / 1000] if request["submitted"] else []
    return list(events.values())


def _check_request(sync, request, events):
    """别的客户端或本轮之前的任务不能代替回车请求。"""
    if not request:
        reason = "本轮未下发历史同步请求"
    else:
        event = next(e for e in events if "local_request" in e)
        if not request["submitted"]:
            reason = request.get("error", "提交中断，未确认是否下发")
        elif any(r["result"] == 0 for r in event["responses"]):
            reason = "网关响应历史同步连接失败"
        elif not event.get("packets"):
            reason = "未收到本轮脚本请求对应的同步包"
        elif event["sync_status"] != "PASS":
            reason = "本轮脚本请求对应的同步任务未通过"
        else:
            return
        reason = f"taskId={request['taskId']} {reason}"
    sync["errors"].append(reason)
    sync["status"] = "FAIL"


def overlapping(tasks):
    pairs = []
    for left, right in combinations(tasks, 2):
        if left["mac"] == right["mac"]:
            continue
        start = max(left["started_at"], right["started_at"])
        end = min(t["ended_at"] if t["ended_at"] is not None else t["last_at"] for t in (left, right))
        if start < end:
            pairs.append(dict(left=[left["mac"], left["taskId"]], right=[right["mac"], right["taskId"]],
                              from_time=start, to_time=end,
                              both_passed=left["status"] == right["status"] == "PASS"))
    return pairs


def evaluate(collector, now=None):
    now = time.time() if now is None else now
    c = collector.config
    devices, tasks = {}, []
    failures = list(collector.errors)
    strict = c["sleep_lifecycle_assertions"]["timing_mode"] == "strict"
    for mac, streams in collector.devices.items():
        sections = {k: validate_stream(k, streams[k], c) for k in ("broadcast", "connected_data")}
        sections["sleep_sync"] = validate_sync(mac, streams["sleep_sync"], c, now)
        sections["lifecycle"] = validate_lifecycle(streams, c, now, collector.interruptions)
        events = None
        if {"connect_command", "connect_response"}.intersection(collector.channels.values()):
            request = collector.requests.get(mac)
            events = connection_events(streams, sections["sleep_sync"], request)
            if collector.sleep_trigger == "enter":
                _check_request(sections["sleep_sync"], request, events)
        statuses = [s["status"] for k, s in sections.items()
                    if (k != "lifecycle" or strict) and s["status"] != "DISABLED"]
        for key, part in sections.items():
            for reason in part["errors"]:
                failures.append(dict(mac=mac, channel=key, reason=reason))
        tasks.extend(sections["sleep_sync"]["tasks"])
        status = "PASS" if statuses and all(s == "PASS" for s in statuses) else "UNVERIFIED"
        if any(s["status"] == "FAIL" for s in sections.values()):
            status = "FAIL"
        devices[mac] = dict(status=status, **sections)
        if events is not None:
            devices[mac]["connection_events"] = events

    overlaps = overlapping(tasks)
    sync = c["sleep_sync_assertions"]
    if (sync["enabled"] and sync["multi_device"]["require_overlapping_tasks"]
            and not any(pair["both_passed"] for pair in overlaps)):
        failures.append(dict(reason="没有不同设备的成功同步任务发生时间重叠"))
    passed = [m for m, d in devices.items() if d["status"] == "PASS"]
    required = len(devices) if c["devices"]["require_all_devices"] else 1
    status = "PASS" if len(passed) >= required else "UNVERIFIED"
    if failures:
        status = "FAIL"
    if collector.stop_reason == "手动停止" and status == "PASS":
        status = "UNVERIFIED"
    ended = collector.ended_at if collector.ended_at is not None else now
    timing = dict(started_at=collector.started_at, subscribed_at=collector.subscribed_at,
                  ended_at=ended, planned_seconds=c["capture"]["duration_seconds"],
                  stop_reason=collector.stop_reason)
    return dict(run_id=collector.run_id, gateway=c["gateway"]["usbmac"], excluded=c["devices"]["exclude"],
                timing=timing, outside=collector.outside, channel_messages=collector.channel_messages.copy(),
                sleep_trigger=collector.sleep_trigger,
                evaluated_at=now, status=status, messages=collector.messages, devices=devices,
                overlaps=overlaps, interruptions=collector.interruptions, failures=failures,
                lifecycle_mode=c["sleep_lifecycle_assertions"]["timing_mode"])
