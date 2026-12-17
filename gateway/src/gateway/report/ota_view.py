"""从已有的任务和接收流水生成 OTA 阅读视图，不重新判定测试结果。"""

from bedband.report.html_report import stamp

LABELS = {"UNVERIFIED": "待确认", "BLOCKED": "条件不足", "PASS": "通过", "FAIL": "未通过",
          "TIMEOUT": "等待超时", "ERROR": "执行异常"}
KINDS = {"AMBIGUOUS": "无法区分指令", "POST_RESULT_PROGRESS": "终报后继续上报",
         "POST_RESULT_AGAIN": "终报后再次收到结果", "UNMATCHED": "未匹配", "INVALID_FIELD": "关联字段异常",
         "LATE": "迟到", "DUPLICATE": "重复报文", "RETAINED": "保留消息", "MALFORMED": "无法解析"}


def summary(report, sent, replies):
    status = report["status"]
    title = "测试" + LABELS.get(status, status)
    why = report.get("reason") or "请结合下方记录检查实际结果。"
    advice = "按时间和任务号核对收发记录，确认设备当前状态后再决定是否重试。"
    if status == "PASS":
        why = "脚本检查符合本用例预期。异常用例中，网关按预期拒绝指令也算测试通过。"
        advice = "如涉及实际升级，请再读取设备版本，核对目标固件。"
    outcomes = {"success": "升级成功", "url_failure": "无效地址请求失败（阶段未上报）",
                "rejected": "参数被拒绝", "transfer_failure": "传输失败",
                "download_failure": "下载失败", "device_failure": "设备侧失败", "group": "组升级"}
    results = [outcomes.get(a.get("outcome")) for a in report.get("attempts", [])]
    if results and all(results) and status == "PASS":
        why = " → ".join(results) + "。本轮各步骤的响应均符合预期。"
    if status != "PASS" and replies:
        last = replies[-1]["payload"]
        if last.get("msgType") == "progress" and last.get("downloadPercent") == "100%" and "transferPercent" not in last:
            title = "最后一次上报为下载完成，未看到后续升级结果"
            advice = "下载完成只表示网关已取得固件。核对外设是否在线、蓝牙连接和设备版本，确认任务结束前不要重发。"
        if last.get("result") == "0" and last.get("target") and not last.get("mac"):
            title = "网关返回失败，但结果未包含外设地址"
            advice = "按任务号核对网关下载和蓝牙连接日志，确认失败发生在哪个阶段。"
    ids = [t["payload"].get("taskId") for t in sent]
    shared = len(ids) == 2 and ids[0] and ids[0] == ids[1]
    if status == "UNVERIFIED" and shared:
        ambiguous = [e for e in replies if e["kind"] == "AMBIGUOUS"
                     and e["payload"].get("msgType") == "result"]
        if len(ambiguous) == 1 and ambiguous[0]["payload"].get("result") == "0":
            title = "收到一条失败结果，无法确定是哪次升级失败"
            progress = [e["payload"]["transferPercent"] for e in replies
                        if e["kind"] == "MATCHED" and e["candidates"] == [sent[0]["internal_id"]]
                        and "transferPercent" in e["payload"] and e["received_at"] <= sent[1]["started_at"]]
            start = f"首次传输到 {progress[-1]} 时，" if progress else ""
            gap = ambiguous[0]["received_at"] - sent[1]["started_at"]
            why = (f"{start}脚本用相同的任务号（taskId）再次下发升级指令。"
                   f"{gap:.2f} 秒后，网关返回失败（result=0）。两次指令共用一个任务号，"
                   "无法判断网关拒绝了第二次请求，还是第一次升级中断。")
            advice = "先读取设备当前版本，再核对网关日志中第二次下发前后的任务记录。不能据此认定两次升级都失败。"
    elif status != "PASS" and any(e["kind"] == "POST_RESULT_AGAIN" for e in replies):
        title = "同一个任务号在返回结果后继续上报进度"
        advice = "对照两个任务号检查网关日志。不要把同一任务的两次结果分别算给两条指令。"
    elif status == "UNVERIFIED" and replies and replies[-1]["kind"] == "POST_RESULT_PROGRESS":
        last = replies[-1]["payload"]
        stage = ("传输 " + str(last["transferPercent"]) if "transferPercent" in last
                 else "下载 " + str(last.get("downloadPercent", "未知")))
        title = f"终报后仍有进度，最后记录到{stage}"
        why = "脚本结束观察时未收到后续结果，无法据此判断设备是否停止升级。"
        advice = "先核对网关后续日志和设备当前版本，确认升级结束前不要重发。"
    if report.get("mode") == "OFFLINE":
        advice = "本轮使用模拟报文，只能验证脚本行为。实机结论需用真实网关另行确认。"
    return title, why, advice


def render(report, events, pretty, describe, template):
    tasks = report["tasks"]
    ota = [t for t in tasks if "/OTA/" in t["topic"]]
    sent = [t for t in ota if t["submitted"]]
    ids = {t["internal_id"]: i for i, t in enumerate(tasks, 1)}
    replies = [e for e in events if e["topic"].startswith("VS/UPLINK/GE/OTA/RSP/")
               and e.get("payload") and not e.get("retained") and any(i in ids for i in e["candidates"])]
    finals = [e for e in replies if e["payload"].get("msgType") == "result"]
    title, why, advice = summary(report, sent, replies)
    rows = []
    for i, t in enumerate(tasks, 1):
        p = t["payload"]
        text = describe(p, t["topic"], False)
        if t in ota:
            text = "下发升级指令" if t["submitted"] else "升级指令未发出"
            if i > 1 and p.get("taskId") and any(x["payload"].get("taskId") == p["taskId"] for x in tasks[:i-1]):
                text += " · 复用首次任务号"
        rows.append(dict(at=t["started_at"], order=i*2, label=f"指令 {i}", text=text, tone="send",
                         payload=p, topic=t["topic"], note="", task=p.get("taskId")))
    for e in events:
        p = e.get("payload") or {}
        targets = [ids[k] for k in e["candidates"] if k in ids]
        label = "指令 " + " / ".join(map(str, targets)) if targets else "未关联"
        kind = e["kind"]
        note = KINDS.get(kind, "")
        tone = "warn" if note else ""
        text = describe(p, e["topic"], True)
        if "/OTA/" in e["topic"]:
            if len(targets) == 1 and p.get("target"):
                expected = tasks[targets[0]-1]["payload"].get("target")
                if expected and p["target"] != expected:
                    note = " · ".join(filter(None, (note, f"target={p['target']}，预期 {expected}")))
                    tone = "warn"
            if p.get("msgType") == "result":
                text = {"0": "网关返回失败", "1": "网关返回成功"}.get(str(p.get("result")), "网关返回结果")
                text += f" · result={p.get('result', '缺失')}"
                if "transferPercent" in p:
                    text += f" · 传输 {p['transferPercent']}"
                tone = {"0": "bad", "1": "good"}.get(str(p.get("result")), "warn")
            elif "transferPercent" in p:
                text = f"固件传输 {p['transferPercent']}"
            elif "downloadPercent" in p:
                text = f"固件下载 {p['downloadPercent']}"
        # 同一毫秒触发第二条发送时，将第一条的触发进度排在前面。
        rows.append(dict(at=e["received_at"], order=2*max(targets, default=len(tasks))+1,
                         label=label, text=text, tone=tone, payload=e["payload"], topic=e["topic"],
                         note=note, task=p.get("taskId")))
    rows.sort(key=lambda r: (r["at"], r["order"]))
    def unique(values):
        return "、".join(dict.fromkeys(str(v) for v in values if v)) or "—"
    payloads = [t["payload"] for t in ota]
    devices = unique(f"{p.get('target') or '型号缺失'} · {d['mac']}" for p in payloads
                     for d in (p.get("device") or []) if isinstance(d, dict) and d.get("mac"))
    files = unique(p["url"].split("?")[0].split("/")[-1] for p in payloads if p.get("url"))
    tasks_used = unique(p.get("taskId") for p in payloads)
    return template.render(category="OTA",
        r=report, status=LABELS.get(report["status"], report["status"]), title=title, why=why,
        advice=advice, device=devices, files=files, tasks_used=tasks_used, sent=len(sent),
        gateway=unique(t["topic"].split("/")[-1] for t in ota), received=len(replies),
        finals=len(finals), rows=rows, pretty=pretty, stamp=stamp,
        multiple=len({p.get("taskId") for p in payloads}) > 1)
