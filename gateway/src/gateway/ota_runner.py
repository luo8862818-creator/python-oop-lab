"""单个 OTA 场景。自动重连不会重新进入 publish。"""
from time import monotonic

from .console import detail
from .mqtt.executor import TransportError
from .protocol.ota import evaluate


def run_ota(session, row, commands, *, intervention=None):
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

    def publish(cmd):
        task = session.publish(**cmd["request"], match=cmd["match"], timeout=cmd["timeout"],
                               response_macs=cmd.get("response_macs", ()),
                               final_match={"msgType": "result"})
        tasks.append(task)
        return task

    def collect(index):
        task = tasks[index]
        session.wait_response(task)
        result = evaluate(commands[index], task)
        result.update(internal_id=task.internal_id, expected=commands[index]["expect"])
        results.append(result)
        if result["status"] == "PASS":
            fields = ["taskId", "usbmac", "target", "msgType", "result"]
            if result["outcome"] != "rejected":
                fields.extend(["mac", "downloadPercent"])
            if "transferPercent" in task.final or task.device_finals:
                fields.append("transferPercent")
            for field in fields:
                checks.append(dict(field=f"#{index + 1} {field}", op="符合预期", passed=True))
                detail(f"✓ {field} 符合预期")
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
            progress = session.wait_progress(first, "transferPercent", row["trigger"],
                                             commands[0]["timeout"], where={"msgType": "progress"})
            if progress is None:
                if first.status in ("ERROR", "TIMEOUT"):
                    return finish(first.status, first.reason)
                return finish("UNVERIFIED", "未观察到指定传输进度，未追加下发")
            if first.status != "WAITING" or first.final is not None:
                return finish("UNVERIFIED", "触发前首条任务已结束，未追加下发")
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
                second = publish(commands[1])
                if second.status == "ERROR":
                    return finish("ERROR", second.reason)
                if first.match == second.match:
                    seen = session.wait_candidate(mark, second, commands[1]["timeout"])
                    if second.publish_state not in ("SENT", "ACKED"):
                        return finish("ERROR", "重复指令的 MQTT 发布未得到确认")
                    if not seen:
                        return finish("TIMEOUT", "重复下发后未观察到候选最终结果")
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
                if result["status"] != "PASS":
                    break
    except TransportError as exc:
        return finish("ERROR", str(exc))
    for status in ("ERROR", "TIMEOUT", "FAIL", "UNVERIFIED"):
        for result in results:
            if result["status"] == status:
                return finish(status, result["reason"])
    return finish("PASS")
