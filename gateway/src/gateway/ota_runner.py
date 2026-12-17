"""单个 OTA 场景。自动重连不会重新进入 publish。"""
from time import monotonic

from .console import detail, emit
from .mqtt.executor import TransportError
from .mqtt.session import WindowClosed
from .protocol.ota import DEFAULT_REPEAT_QUIET_SECONDS, check_device, evaluate


IN_PROGRESS = frozenset(f"{n}%" for n in range(10, 100, 10))


def trigger(session, task, field, value, notes=None):
    hit = session.wait_progress(task, field, value, task.deadline - task.start, where={"msgType": "progress"})
    if not hit or task.status != "WAITING" or task.final is not None:
        if task.status in ("TIMEOUT", "ERROR"):
            return dict(status=task.status, reason=task.reason)
        expected = "进行中" if value == IN_PROGRESS else value
        return dict(status="UNVERIFIED", reason=f"未在任务结束前命中 {field}={expected}，未追加操作")
    try:
        if any(hit.get(k) != task.payload[k] for k in ("taskId", "usbmac")):
            raise ValueError("任务号或网关不一致")
        check_device(task.payload, hit)
        if notes is not None:
            notes.append(dict(trigger=field, value=hit[field], taskId=hit["taskId"]))
        if value == IN_PROGRESS and any(e["payload"].get(field) == "100%" for e in task.responses):
            return dict(status="UNVERIFIED", reason=f"{field} 已结束，未追加操作")
    except ValueError as exc:
        reason = f"触发报文异常：{exc}，未追加操作"
        emit(reason + "。继续监听原任务，等待终报。")
        final = session.wait_response(task)
        end = f"原任务终报 result={final.get('result')}" if final else task.reason
        return dict(status="FAIL", reason=f"{reason}。{end}")


def run_ota(session, row, commands, *, intervention=None, confirm=None):
    flow = row.get("flow", "sequence")
    results = []
    tasks = []
    checks = []
    start = monotonic()

    def finish(status, reason=""):
        business = {item["business"] for item in results}
        return dict(command="OTA", name=row["name"], status=status, reason=reason,
                    business=next(iter(business)) if len(business) == 1 else "MIXED" if business else "UNKNOWN",
                    attempts=results, checks=checks, elapsed=monotonic() - start)

    def publish(cmd, during=None):
        if cmd["expect"] == "rejected":
            emit(f"参数异常测试，第 {len(tasks)+1} 条，预期直接拒绝。若出现进度，请先核实设备状态。")
        task = session.publish(**cmd["request"], during=during, match=cmd["match"], timeout=cmd["timeout"],
                               response_macs=cmd.get("response_macs", ()),
                               final_match={"msgType": "result"})
        tasks.append(task)
        return task

    def collect(index):
        task = tasks[index]
        session.wait_response(task)
        result = evaluate(commands[index], task)
        if task.status == "TIMEOUT" and not task.responses and commands[index]["expect"] == "rejected":
            # 不放宽匹配条件。只提示本次发送后、相同网关的无编号错误报文。
            for event in session.records((0, 0)).events:
                data = event["payload"] or {}
                if (event["arrival"] >= task.start and event["topic"] == task.response_topic
                        and not event["retained"] and data.get("usbmac") == commands[index]["usbmac"]
                        and not data.get("taskId") and data.get("msgType") == "result"
                        and data.get("result") == "0"):
                    result.update(status="UNVERIFIED", outcome="unattributed",
                                  reason="收到缺少 taskId 的失败终报，无法确认归属")
                    break
        result.update(internal_id=task.internal_id, expected=commands[index]["expect"],
                      taskId=task.payload.get("taskId"), target=task.payload.get("target"),
                      started_at=task.started_at, elapsed=task.elapsed, response_count=len(task.responses))
        results.append(result)
        if result["status"] == "PASS":
            fields = ["taskId", "usbmac", "target", "msgType", "result"]
            if result["outcome"] not in ("rejected", "url_failure"):
                fields.extend(["mac", "downloadPercent"])
            if "transferPercent" in task.final or task.device_finals:
                fields.append("transferPercent")
            for field in fields:
                checks.append(dict(field=f"#{index + 1} {field}", op="符合预期", passed=True))
        detail(f"第 {index + 1} 条指令 · {result['status']} {result['reason']}")
        return result

    try:
        session.connect()
        for cmd in commands:
            session.subscribe(cmd["request"]["response_topic"])
        if flow == "interrupt" and not intervention:
            return finish("BLOCKED", "缺少人工干预入口")
        if flow in ("repeat", "interrupt"):
            first = publish(commands[0])
            stop = trigger(session, first, "transferPercent", row["trigger"])
            if stop:
                return finish(**stop)
            if flow == "interrupt":
                if not intervention("interrupt"):
                    return finish("BLOCKED", "未确认传输中断")
                result = collect(0)
                if result["status"] != "PASS":
                    return finish(result["status"], result["reason"])
                if not intervention("restore"):
                    return finish("BLOCKED", "未确认设备已恢复，未重新下发")
                publish(commands[1])
                collect(1)
            else:
                mark = session.mark()
                second = publish(commands[1], during=first)
                if second.status == "ERROR":
                    return finish("ERROR", second.reason)
                if first.match == second.match:
                    seen = session.wait_candidate(mark, second, commands[1]["timeout"])
                    if second.publish_state not in ("SENT", "ACKED"):
                        return finish("ERROR", "重复指令的 MQTT 发布未得到确认")
                    if not seen:
                        return finish("TIMEOUT", "重复下发后未观察到候选最终结果")
                else:
                    quiet = commands[0].get("repeat_quiet_seconds", DEFAULT_REPEAT_QUIET_SECONDS)
                    emit(f"并行观察两条任务。收到一条终报后，连续 {quiet:g} 秒无新进度将结束观察。")
                    session.wait_repeat_pair(mark, first, second, quiet)
                collect(0)
                collect(1)
        elif flow == "parallel":
            for cmd in commands:
                task = publish(cmd)
                if not task.submitted:
                    return finish("ERROR", task.reason)
            for i in range(len(tasks)):
                collect(i)
        else:
            for i, cmd in enumerate(commands):
                publish(cmd)
                result = collect(i)
                if result["status"] == "PASS":
                    continue
                if not confirm or i + 1 == len(commands):
                    break
                if result.get("outcome") == "unattributed":
                    prompt = "已查日志确认本条被拒绝、无升级在途，继续下一项缺字段测试"
                elif result.get("missing_mac") and cmd["expect"] == "device_failure":
                    prompt = "已查日志确认上一条下载完成且因找不到外设失败，允许开始真实升级"
                else:
                    break
                if not confirm(prompt):
                    break
                result["confirmed"] = True
    except WindowClosed as exc:
        return finish("UNVERIFIED", str(exc))
    except TransportError as exc:
        return finish("ERROR", str(exc))
    for status in ("ERROR", "TIMEOUT", "FAIL", "UNVERIFIED"):
        for result in results:
            if result["status"] == status:
                return finish(status, result["reason"])
    return finish("PASS")
