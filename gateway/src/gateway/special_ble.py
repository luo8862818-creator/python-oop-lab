"""按照单台任务号关联历史同步，使用床带项目的包序、尾包和历史帧校验。"""
from time import time
from uuid import uuid4

from bedband.config_loader import load_config, sleep_only
from bedband.protocol.mac_utils import normalize_mac
from bedband.validators.sync_validator import validate_task

from .config_loader import ROOT
from .config_set import CheckFailed, ConfigSet
from .yaml_cases import build_command, read_yaml

UP = "VS/UPLINK/GE/"
RSP = UP + "CONNECT/RSP/"
SYNC = UP + "CONNECT/SYNC/DATA/"
WAVE = UP + "CONNECT/DATA/"
ADV = UP + "BROADCAST/"


def sleep_rules(usb):
    rules = load_config()
    rules["gateway"]["usbmac"] = usb
    sleep_only(rules)
    return rules


def subscribe_connect(session, p):
    session.subscribe(RSP + p["usb"])


def connect(session, p, mac, action, window=None, *, during=None):
    template = read_yaml(ROOT / "config/templates.yaml")["templates"]["connect_sm02"]
    variables = dict(usbmac=p["usb"], mac=mac, taskId=str(uuid4()))
    cmd = build_command(template, {"override": {"data.action": action}}, variables)
    request = cmd["request"]
    data = request["payload"]["data"]
    if (request["topic"] != "VS/DOWNLINK/GE/CONNECT/" + p["usb"]
            or request["response_topic"] != RSP + p["usb"] or data["mac"] != mac
            or data["usbmac"] != p["usb"] or data["action"] != action
            or request["payload"]["taskId"] != variables["taskId"]):
        raise ValueError("连接模板与目标不一致")
    args = dict(match={"taskId": variables["taskId"]}, timeout=p.get("connect_timeout", cmd["timeout"]))
    if window:
        data.update(now_tz=32, now_timestamp=window[1],
                    start_timestamp=window[0], end_timestamp=window[1], mac=mac.lower())
        request["response_topic"] = SYNC + p["usb"]
        capture = p["rules"]["capture"]
        args.update(timeout=capture["sleep_sync_timeout_seconds"] or capture["duration_seconds"],
                    final_match={"isEnd": True})
    return session.publish(**request, **args, during=during)


def connection_result(session, task):
    reply = session.wait_response(task)
    data = task.payload["data"]
    try:
        valid = bool(reply and reply.get("taskId") == task.payload["taskId"]
                     and reply.get("action") == data["action"]
                     and type(reply.get("result")) is int and reply["result"] in (0, 1)
                     and normalize_mac(reply.get("usbmac")) == data["usbmac"]
                     and normalize_mac(reply.get("mac")) == data["mac"])
    except ValueError:
        valid = False
    return dict(action=data["action"], mac=data["mac"], status=task.status, taskId=task.payload["taskId"],
                elapsed=task.elapsed, valid=valid, success=valid and reply["result"] == 1)


def seen(events, topic, mac):
    for event in events:
        if event["topic"] != topic or event["retained"] or event.get("dup"):
            continue
        payload = event["payload"] or {}
        devices = payload.get("device")
        if not isinstance(devices, list):
            continue
        for device in devices:
            if not isinstance(device, dict):
                continue
            try:
                if "usbmac" in payload and normalize_mac(payload["usbmac"]) != topic.split("/")[-1]:
                    continue
                if normalize_mac(device.get("mac")) == mac and (topic.startswith(ADV) or device.get("data")):
                    return True
            except ValueError:
                continue
    return False


def connections(session, p, notes):
    a, wave = p["a"], WAVE + p["usb"]
    session.subscribe(wave)
    mark = session.mark()

    def waveform(stage, start):
        def samples():
            return [e for e in session.records(start).events if seen([e], wave, a)]
        rows = samples()
        if not rows:
            session.observe(wave, 0, p["timeout"])
            rows = samples()
        notes.append(dict(stage=stage, wave=bool(rows), wave_count=len(rows),
                          first_wave_at=rows[0].get("received_at") if rows else None))
        return bool(rows)

    targets = [a]*10 if p["key"] == "B01" else [p["absent"], a]
    tasks = [connect(session, p, m, "bcgstart") for m in targets]
    results = [connection_result(session, task) for task in tasks]
    notes.extend(results)
    if p["key"] == "B01":
        notes.append(dict(stage="连续连接", accepted=sum(r["success"] for r in results),
                          rejected=sum(r["valid"] and not r["success"] for r in results),
                          invalid=sum(not r["valid"] for r in results)))
        initial_wave = waveform("连续连接后", mark)
        for action in ("bcgstop", "bcgstart"):
            mark = session.mark()
            result = connection_result(session, connect(session, p, a, action))
            notes.append(result)
            if not result["success"]:
                raise CheckFailed("断开或重新连接失败")
    elif results[0]["success"]:
        raise CheckFailed("不存在设备返回成功，请核对现场地址")
    elif not results[-1]["success"]:
        raise CheckFailed("A 未连接成功", tasks[-1].status if not tasks[-1].final else "FAIL")
    found = waveform("重连后" if p["key"] == "B01" else "连接 A 后", mark)
    if not found:
        raise CheckFailed("未确认 A 的波形", "UNVERIFIED")
    if any(not r["valid"] for r in results):
        status = next((t.status for t in tasks if t.status != "RECEIVED"), "FAIL")
        raise CheckFailed("A 有波形，但部分连接请求未收到有效响应", status)
    if p["key"] == "B01" and (not initial_wave or not any(r["success"] for r in results)):
        raise CheckFailed("重连后有波形，首次连续请求未同时确认连接成功及波形", "UNVERIFIED")
    return dict(status="PASS", reason="已确认 A 连接和波形")


def run_ble(session, p, notes, confirm):
    key, a, usb = p["key"], p["a"], p["usb"]
    session.connect()
    subscribe_connect(session, p)
    if key in ("B01", "B02"):
        return connections(session, p, notes)
    session.subscribe(SYNC + usb)

    def broadcasts(stage):
        events = session.observe(ADV + usb, 0, 12)
        found = {mac: seen(events, ADV + usb, mac) for mac in (a, p["b"])}
        notes.append(dict(stage=stage, broadcast=found))
        if not all(found.values()):
            raise CheckFailed(stage + "未观测到两台广播，请排查休眠及掩码",
                              "BLOCKED" if stage == "同步前" else "UNVERIFIED")

    def change(mac, action, during=None):
        result = connection_result(session, connect(session, p, mac, action, during=during))
        notes.append(result)
        if not result["success"]:
            raise CheckFailed(f"{mac} {action} 未确认成功", "UNVERIFIED")

    if key == "B06":
        probe = ConfigSet(session, dict(id=key, name=key, expect="observe", override={}), usb, p["timeout"])

        def scan_settings(stage):
            data = probe.read(stage + " GET")
            keys = ("scan_report_time", "scan_after_conn_enable", "scan_duty_after_conn",
                    "sm02_filter_mask", "filter_rssi")
            values = {k: data[k] for k in keys if k in data}
            notes.append(dict(stage=stage, scan_settings=values))
            return values

        before = scan_settings("同步前扫描配置")
        if not before:
            raise CheckFailed("未读到扫描或过滤配置，未开始同步", "BLOCKED")
        session.subscribe(ADV + usb)
        broadcasts("同步前")
    history = p.get("history", 0)
    start = int(time()*1000) - history * 1000
    prompt = "已开始计时，确认床带已产生本轮睡眠数据"
    if history:
        prompt += f"（含计时前 {history} 秒历史）"
    if key in ("B03", "B04", "B05", "B07"):
        prompt += "（需要多包历史，若仅有尾包请延长采集时间）"
    if not confirm(prompt):
        raise CheckFailed("未发出同步", "BLOCKED")
    window = (start, int(time()*1000))
    if window[1] <= start:
        raise CheckFailed("采集时间不足", "BLOCKED")
    notes.append(dict(window=window))

    def sync(mac, during=None):
        return connect(session, p, mac, "datasync", window, during=during)

    def collect(task):
        session.wait_response(task)
        mac = normalize_mac(task.payload["data"]["mac"])
        rows = [dict(received_at=e["received_at"], item=e["payload"])
                for e in session.records((0, 0)).events if e["topic"] == SYNC + usb
                and not e["retained"] and e["payload"]
                and e["payload"].get("taskId") == task.payload["taskId"]]
        if not rows:
            result = dict(mac=mac, taskId=task.payload["taskId"], status=task.status, packets=0,
                          errors=["未收到同步包 " + mac], connection_failed=False, transport=task.status)
            notes.append(result)
            return result
        result = validate_task(mac, task.payload["taskId"], rows, p["rules"], time())
        result["transport"] = task.status
        try:
            result["identity_error"] = any(normalize_mac(row["item"].get("mac")) != mac
                                           or normalize_mac(row["item"].get("usbmac")) != usb for row in rows)
        except ValueError:
            result["identity_error"] = True
        if result["identity_error"]:
            result.update(status="FAIL")
        elif task.status != "RECEIVED":
            result.update(status=task.status)
        if result["history"]["status"] == "UNVERIFIED" and result["status"] == "PASS":
            result.update(status="UNVERIFIED")
        notes.append(result)
        return result

    first = sync(a)
    if key in ("B03", "B04", "B05"):
        hit = session.wait_progress(first, "isEnd", False, first.deadline-first.start,
                                    where={"connResult": 1})
        if not hit or first.status != "WAITING" or first.final is not None:
            result = collect(first)
            if result["connection_failed"]:
                raise CheckFailed("床带连接失败，未执行干预")
            if result["status"] != "PASS":
                reason = next(iter(result["errors"]), "未完整结束")
                raise CheckFailed(f"首次同步校验失败，未干预：{reason}", result["status"])
            reason = "仅收到单包尾包，请延长采集时间" if result["packets"] == 1 else "干预前已收到尾包"
            raise CheckFailed("首次同步通过，" + reason, "BLOCKED")
        try:
            matched = normalize_mac(hit.get("mac")) == a and normalize_mac(hit.get("usbmac")) == usb
        except ValueError:
            matched = False
        if not matched:
            raise CheckFailed("中间包设备不匹配，未执行干预")
        if key == "B03":
            change(a, "bcgstop", during=first)
            change(a, "bcgstart")
        if key == "B05":
            if not confirm("现在断开网关网络，确认在同步结束前完成"):
                raise CheckFailed("未确认中断", "UNVERIFIED")
            if not confirm("恢复网络并确认旧任务结束，允许重新同步"):
                raise CheckFailed("未确认恢复", "BLOCKED")
            session.connect()
        second = sync(a, during=first if key == "B04" else None)
        original = collect(first)
        retry = collect(second)
        notes.append(dict(stage="原任务与新任务", original_id=original["taskId"], new_id=retry["taskId"],
                          original_status=original["status"], new_status=retry["status"],
                          same_request_window=first.payload["data"] == second.payload["data"],
                          original_end=original.get("ended_at"),
                          new_request_at=second.started_at,
                          original_complete_before_retry=original["status"] == "PASS"
                          and original.get("ended_at") is not None and original["ended_at"] <= second.started_at))
        if original["taskId"] == retry["taskId"] or first.payload["data"] != second.payload["data"]:
            raise CheckFailed("重试未使用独立任务号或原同步区间")
        if original.get("identity_error") or retry.get("identity_error"):
            raise CheckFailed("同步包设备或网关归属错误")
        if key == "B04":
            if any(t.get("ended_at") and t["status"] == "FAIL" for t in (original, retry)):
                raise CheckFailed("重复同步收到尾包，但包序或历史帧校验失败")
            if original["status"] != "PASS" or retry["status"] != "PASS":
                raise CheckFailed("重复同步未全部完成，请检查两次任务记录", "UNVERIFIED")
            return dict(status="PASS", reason="两次同步独立完成，包序与历史帧均通过")
        if retry["status"] != "PASS":
            raise CheckFailed("恢复后同步未通过", retry["status"])
        if original["connection_failed"] or (original["status"] == "FAIL" and original.get("ended_at")):
            raise CheckFailed("原任务有连接或完整性错误，重试成功不能抵消原任务异常")
        return dict(status="PASS", reason=f"首次同步 {original['status']}，恢复后同步通过")

    if key == "B07":
        second = sync(p["b"])
        left, right = collect(first), collect(second)
    else:
        left = collect(first)
        change(a, "bcgstop")
        if left["status"] != "PASS":
            raise CheckFailed("A 同步未通过，未请求 B", left["status"])
        right = collect(sync(p["b"]))
        change(p["b"], "bcgstop")
    for status in ("ERROR", "TIMEOUT", "FAIL", "UNVERIFIED"):
        if any(r["status"] == status for r in (left, right)):
            raise CheckFailed("同步或历史帧校验未通过，查看专项记录", status)
    if key == "B07":
        overlap = min(left["ended_at"], right["ended_at"]) - max(left["started_at"], right["started_at"])
        notes.append(dict(overlap_seconds=max(0, overlap)))
        if overlap <= 0:
            raise CheckFailed("只观测到串行或单包，未覆盖任务交叠", "UNVERIFIED")
    else:
        after = scan_settings("同步后扫描配置")
        broadcasts("同步后")
        if before != after:
            raise CheckFailed("同步前后扫描或过滤配置不同，请核对网关", "UNVERIFIED")
    return dict(status="PASS", reason="已核对两台设备的同步包、任务归属和专项条件")
