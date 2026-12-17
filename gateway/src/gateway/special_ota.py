"""复用现有 OTA 终报校验，跨指令场景只在命中指定阶段后继续。"""
from .config_set import CheckFailed, ConfigSet
from .ota_runner import run_ota, trigger
from .protocol.ota import evaluate
from .special_ble import connect, connection_result, subscribe_connect


def run_upgrade(session, p, notes, confirm):
    key, cmds = p["key"], p["cmds"]

    def intervene(action):
        return confirm("现在断开外设电源" if action == "interrupt" else "上电并确认可重新升级")

    if key not in ("O02", "O04", "O07", "O09", "O11", "O12"):
        result = run_ota(session, p["row"], cmds, intervention=intervene, confirm=confirm)
        notes.extend(result["attempts"])
        return result

    session.connect()
    session.subscribe(cmds[0]["request"]["response_topic"])
    if key == "O07":
        subscribe_connect(session, p)
    if key == "O11":
        probe = ConfigSet(session, dict(id=key, name=key, expect="observe", override={}),
                          p["usb"], p["timeout"])
        original = probe.read("切换前 GET").get("mqtt_server")
        if not isinstance(original, dict):
            raise CheckFailed("原 Broker 无法核对，未开始升级", "BLOCKED")

    def send(cmd):
        return session.publish(**cmd["request"], match=cmd["match"], timeout=cmd["timeout"],
                               final_match={"msgType": "result"})

    def finish(i, task):
        session.wait_response(task)
        out = evaluate(cmds[i], task)
        notes.append(dict(index=i + 1, **out))
        return out

    if key == "O12" and not confirm("请先在固定 URL 提供兼容包 P，确认已记录 P/Q 哈希和版本"):
        raise CheckFailed("未确认包 P", "BLOCKED")
    first = send(cmds[0])
    if key == "O09":
        out = finish(0, first)
        if out.get("outcome") == "success":
            return dict(status="FAIL", reason="错包返回升级成功，立即核验版本与设备状态")
        if out.get("outcome"):
            return dict(status="UNVERIFIED", reason="请核对失败阶段及实机版本，不能仅凭失败认定已校验型号")
        return out
    if key == "O12":
        out = finish(0, first)
        if out["status"] != "PASS":
            return out
        if not confirm("实机版本确认为 P，已在原 URL 替换同名包 Q 并校验文件内容"):
            raise CheckFailed("未确认换包，不重发", "BLOCKED")
        out = finish(1, send(cmds[1]))
        if out["status"] == "PASS":
            if not confirm("已读取实机版本并确认是 Q"):
                return dict(status="UNVERIFIED", reason="请核实是否使用旧缓存")
            notes.append("人工核实 P、Q 版本")
        return out
    field = "downloadPercent" if key in ("O04", "O11") else "transferPercent"
    value = "100%" if key == "O11" else "30%"
    stop = trigger(session, first, field, value)
    if stop:
        return stop
    if key == "O04" and any(e["payload"].get("downloadPercent") == "100%" for e in first.responses):
        return dict(status="UNVERIFIED", reason="下载已经完成，未中断")
    notes.append({field: value})
    if key == "O02":
        second = send(cmds[1])
        results = [finish(0, first), finish(1, second)]
        if results[0]["status"] == "PASS" and results[1].get("outcome") == "rejected":
            return dict(status="UNVERIFIED", reason="A 完成，B 被拒绝，请确认并发策略")
        return next((r for r in results if r["status"] != "PASS"), results[0])
    if key == "O07":
        side = connect(session, p, p["a"], p["action"])
        out = finish(0, first)
        side_result = connection_result(session, side)
        notes.append(side_result)
        if out["status"] != "PASS":
            return out
        if not side_result["valid"]:
            return dict(status="UNVERIFIED", reason="未获得可核对的 CONNECT 响应，检查冲突任务记录")
        return dict(status="UNVERIFIED", reason="已记录冲突响应，请复查蓝牙状态与冲突处理策略")
    if key == "O11":
        if not confirm("现在人工切换测试 Broker 并在两端抓取终报，完成后恢复原配置"):
            return dict(status="UNVERIFIED", restore="FAILED", reason="请检查并恢复原 Broker")
        try:
            restored = probe.read("恢复后 GET").get("mqtt_server") == original
        except CheckFailed:
            restored = False
        notes.append(dict(broker_restored=restored))
        if not restored:
            return dict(status="FAIL", restore="FAILED", reason="原 Broker 未恢复，请现场处理")
        if first.final:
            finish(0, first)
        return dict(status="UNVERIFIED", restore="VERIFIED",
                    reason="需比对双方日志和实际版本，原会话无法验证另一端")
    if not confirm("现在中断网关 Wi-Fi，确认在下载完成之前断开"):
        raise CheckFailed("未确认下载中断", "UNVERIFIED")
    if not confirm("恢复 Wi-Fi，确认网关重新上线且旧任务已结束，允许重新升级"):
        raise CheckFailed("未确认恢复，未重发", "BLOCKED")
    initial = finish(0, first) if first.final else None
    if initial and not initial.get("outcome"):
        return initial
    if not initial:
        notes.append("首轮无终报，依赖现场确认旧任务已结束")
    session.connect()
    out = finish(1, send(cmds[1]))
    if out["status"] == "PASS" and not initial:
        return dict(status="UNVERIFIED", reason="重试成功，首轮无终报，需对照现场日志")
    return out
