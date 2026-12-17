"""将测试判定、网关响应和实际回读分开呈现。"""
from collections import Counter
import json

FIELDS = {"model": "网关型号", "version": "固件版本", "filter_rssi": "信号过滤阈值",
          "scan_report_time": "扫描上报周期", "scan_duty_after_conn": "连接后扫描占空比",
          "scan_after_conn_enable": "连接后扫描开关", "net_log_level": "网络日志等级",
          "net_log_enable": "网络日志开关", "env_report_enable": "环境上报开关",
          "env_report_interval": "环境上报周期", "conn_queue_timeout": "连接队列超时",
          "auto_reset_time": "自动复位时间", "auto_reboot_enable": "自动重启开关"}
ACTIONS = {"get": "查询配置", "set": "修改配置", "reboot": "重启网关", "bcgstart": "连接",
           "bcgstop": "断开", "datasync": "同步睡眠数据"}
STATES = {"TIMEOUT": "等待超时", "ERROR": "执行异常", "UNVERIFIED": "待确认",
          "WAITING": "尚未结束", "FAIL": "失败", "RECEIVED": "已收到响应"}
RESTORE = {"VERIFIED": "已回读确认恢复", "FAILED": "未确认恢复", "NOT_NEEDED": "无需恢复"}


def obj(value):
    return value if isinstance(value, dict) else {}


def display(v):
    return json.dumps(v, ensure_ascii=False)


def action(task):
    p = obj(task["payload"])
    return obj(p.get("data")).get("action", p.get("action"))


def outcome(task):
    if not task.get("submitted"):
        return "未发出"
    if task.get("status") != "RECEIVED":
        return STATES.get(task.get("status"), "未确认")
    final = obj(task.get("final"))
    if action(task) == "datasync" and final.get("isEnd") is True:
        return "收到尾包"
    result = final.get("result")
    if type(result) is int and result in (0, 1):
        return "成功" if result else "网关返回失败"
    return "已收到响应"


def view(r, events):
    tasks = r["tasks"]
    obs = [x for x in r.get("observations", []) if isinstance(x, dict)]
    key = r["case_id"]
    checks = [x for x in r.get("checks", []) if isinstance(x, dict)]
    requests = []
    for i, task in enumerate(tasks, 1):
        data = obj(obj(task["payload"]).get("data"))
        requests.append((i, ACTIONS.get(action(task), "协议测试"), data.get("mac", "—"),
                         outcome(task), task.get("elapsed")))
    count = Counter(x[3] for x in requests)
    submitted = sum(bool(t["submitted"]) for t in tasks)
    restore = RESTORE.get(r.get("restore"))
    title = {"PASS": "本轮检查符合用例预期", "FAIL": "本轮检查未通过", "TIMEOUT": "未在规定时间内收到响应",
             "ERROR": "测试中断或执行异常", "BLOCKED": "测试条件不足"}.get(r["status"], "需要进一步确认")
    why = r.get("reason") or f"已提交 {submitted} 条指令，收到 {sum(t.get('status') == 'RECEIVED' for t in tasks)} 条可关联的最终响应。"
    advice = "按下方指令顺序核对异常响应和任务号，再检查网关日志。" if r["status"] != "PASS" else "保留本轮结果，作为复测对照。"
    tables = []
    reads = [obj(t.get("final")) for t in tasks if action(t) == "get" and obj(t.get("final")).get("result") == 1]
    writes = [t for t in tasks if action(t) == "set" and t.get("submitted")]
    original = r.get("original") or {}
    observed = next((o["readback"] for o in obs if "readback" in o), r.get("readback") or {})
    if original:
        # 恢复 SET 在设置后 GET 之后；只展示实际测试阶段的目标值。
        n = next((i for i, t in enumerate(tasks) if action(t) == "get" and i > 0), len(tasks))
        changes = [t["payload"] for t in tasks[:n] if t.get("submitted") and
                   (action(t) == "set" or (key == "SET-012" and action(t) is None))]
        rows = []
        for field, old in original.items():
            values = [display(p[field]) for p in changes if field in p]
            final = reads[-1] if reads and r.get("restore") == "VERIFIED" else {}
            rows.append((FIELDS.get(field, field), display(old), " → ".join(values) or "未设置",
                         display(observed[field]) if field in observed else "未记录",
                         display(final[field]) if field in final else "未确认"))
        tables.append(("配置前后对比", ["配置项", "原值", "首次设置阶段", "测试回读", "恢复回读"], rows))
        if len(rows) == 1 and changes and writes and observed and not key.startswith("EFFECT"):
            field, old, requested, actual, _ = rows[0]
            reply = outcome(writes[0])
            if len(changes) == 1 and reply == "网关返回失败":
                title = f"网关拒绝将{field}设为 {requested}"
                why = f"原值为 {old}，网关返回失败（result=0），设置后回读为 {actual}。"
                if key in ("C01", "C02", "C03") and r["status"] == "PASS":
                    why += "本项通过表示拒绝后配置未变且广播继续。"
                elif r["status"] == "PASS":
                    why += "本项预期网关拒绝该值，因此测试通过。"
            elif reply == "成功" and len(changes) == 1:
                title = f"{field}原值 {old}，请求 {requested}，回读 {actual}"
            elif key == "C06":
                title = f"连续下发 {len(changes)} 次设置，最终回读为 {actual}"
            if key == "C01" and r["status"] != "PASS":
                advice = "向研发确认周期 0 应被拒绝还是用于停止上报，再判定是否符合要求。"
    elif reads and not writes:
        rows = [(name, k, display(reads[-1][k])) for k, name in FIELDS.items() if k in reads[-1]]
        if rows:
            tables.append(("最近一次查询结果", ["配置项", "协议字段", "实际返回"], rows))
        if key.startswith("GET-") and r["status"] == "PASS":
            title = "网关已响应配置查询"
            why = "本轮只读取网关配置，未修改参数。当前配置见下表。"
            advice = "核对网关型号、版本和目标参数。实际广播频率需要另行观测。"
    windows = []
    for o in obs:
        if "count" in o and ("stage" in o or "label" in o):
            times = [x for x in o.get("intervals", o.get("intervals_seconds", [])) if type(x) in (float, int)]
            windows.append((o.get("stage") or o.get("label"), o["count"],
                            f"{sum(times)/len(times):.3f} 秒" if times else "—"))
    if windows:
        tables.append(("实际观测", ["阶段", "收到条数", "平均间隔"], windows))
        if key in ("C01", "C02", "C03") and len(windows) >= 2:
            why += f" 设置前收到 {windows[0][1]} 条广播，设置后收到 {windows[1][1]} 条。"
    if key == "B01" and tasks:
        initial = [t for t in tasks[:10] if action(t) == "bcgstart" and t.get("submitted")]
        counts = Counter(map(outcome, initial))
        title = f"前 {len(initial)} 次连接中，{counts['成功']} 次返回成功，{counts['等待超时']} 次超时"
        follow = [f"{x[1]}：{x[3]}" for x in requests[10:]]
        why = "。".join(follow) or "未记录后续操作"
        if len(requests) < 12:
            why += "。未执行最后的重新连接"
        why += "。超时表示脚本没有收到对应的响应，不能据此认定设备未连接。"
        advice = "核对网关对重复连接的处理规则，先确认床带当前连接状态，再单独验证断开和重连。"
    elif key == "B02":
        why = "；".join(f"第{i}次连接 {mac}：{state}" for i, _, mac, state, _ in requests)
        if any(o.get("wave") for o in obs):
            why += "。已收到 A 的波形。"
        else:
            advice = "请核对第二台设备的实际波形数据。"
    for o in obs:
        if "broadcast" in o:
            tables.append((o.get("stage", "") + "广播", ["设备", "广播状态"],
                           [(mac, "已收到" if ok else "未收到") for mac, ok in o["broadcast"].items()]))
    sync = [o for o in obs if "packets" in o and "mac" in o]
    if sync:
        tables.append(("睡眠数据完整性", ["设备", "包数", "缺包", "重复", "尾包位置", "检查结果"],
                       [(o["mac"], o["packets"], o.get("missing_count", "—"), len(o.get("duplicates", [])),
                         str(o.get("end_positions") or "未收到"), "通过" if o.get("status") == "PASS"
                         else "；".join(map(str, o.get("errors", [])[:2])) or "未通过") for o in sync]))
        if r["status"] == "BLOCKED" and sync[0].get("packets") == 1:
            advice = "本次首包就是尾包。请延长采集时间，确保床带持续产生历史数据，再重测。"
        elif r["status"] != "PASS":
            advice = "对照设备地址和任务号检查缺包、重复及尾包。中断前与重试后的数据应分开验证。"
    if key in ("C05", "SET-017") and original and observed:
        changed = [FIELDS.get(k,k) for k,v in original.items() if k in observed and observed[k] != v]
        if set(original) <= observed.keys():
            if writes and outcome(writes[0]) == "网关返回失败" and changed:
                title = "网关返回失败，但配置发生了变化"
            why = ("修改后发生变化的字段为" + "、".join(changed) if changed else "两个字段回读均保持原值") + "。"
            advice = "核对研发对合法与非法字段同时提交的处理要求，确认是否允许部分生效。"
    if key == "C07" and observed and original and writes:
        why = "上电后回读值" + ("与下发值一致。" if observed.get("filter_rssi") == writes[0]["payload"].get("filter_rssi")
                              else "与下发值不同。")
        advice = "结合断电时点核对应何时保存配置，再判定是否符合要求。"
    if r.get("mode") == "OFFLINE":
        advice = "这次使用模拟数据。实机生效情况需要在目标网关上单独验证。"
    if restore == "未确认恢复":
        title = "原配置尚未确认恢复"
        advice = "暂停后续设置，先核对备份和当前配置，恢复原值并重新查询确认。"
    if checks:
        tables.append(("脚本检查", ["检查项", "要求", "结果"],
                       [(FIELDS.get(c.get("field"), c.get("field")), c.get("op"),
                         "通过" if c.get("passed") else "未通过") for c in checks]))
    if requests:
        tables.append(("逐条执行结果", ["序号", "操作", "外设", "响应情况", "耗时"],
                       [(i, name, mac, state, f"{seconds:.2f} 秒" if seconds is not None else "—")
                        for i, name, mac, state, seconds in requests]))
    return dict(title=title, why=why, advice=advice, restore=restore, tables=tables,
                metrics=[("已下发", submitted), ("收到最终响应", sum(t.get("status") == "RECEIVED" for t in tasks)),
                         ("等待超时", count["等待超时"]), ("收到消息总数", len(events))])
