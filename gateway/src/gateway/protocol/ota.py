"""V1.6 §3.1.9 / §3.1.10，外设 OTA。"""
import re
from dataclasses import replace
from urllib.parse import urlsplit
from uuid import uuid4

from bedband.protocol.mac_utils import normalize_mac

from ..config_loader import ROOT
from ..yaml_cases import build_command, check_keys, read_yaml
from ..yaml_runner import check_rule, validate_rules

PERCENT = re.compile(r"(?:100|[1-9]?0)%")
EXPECT = {"success", "rejected", "device_failure", "download_failure",
          "transfer_failure", "observe"}
BAD_URL = "https://missing.invalid/not-found.bin"


def scenarios():
    rows = read_yaml(ROOT / "cases/ota/scenarios.yaml")
    result = {}
    for row in rows:
        check_keys(row, ("id", "name", "commands"), ("flow", "trigger"))
        if row["id"] in result or not row["commands"]:
            raise ValueError("OTA 编号重复或指令为空")
        result[row["id"]] = row
    return result


def select_live(enabled, ids, worker=False):
    if not enabled:
        return None
    if worker:
        raise ValueError("实机 OTA 不能在并行 pytest worker 中运行")
    rows = scenarios()
    if not ids or len(ids) != 1 or ids[0] not in rows:
        raise ValueError("请用 --ota-case 指定且只指定一个有效 OTA 编号")
    return rows[ids[0]]


def prepare(row, live_config=None):
    source = read_yaml(ROOT / "config/ota.yaml")
    live = live_config is not None
    env = source["offline"] if not live else dict(live_config["ota"], usbmac=live_config["gateway"]["usbmac"])
    usbmac = normalize_mac(env["usbmac"])
    flow = row.get("flow", "sequence")
    if flow not in ("sequence", "parallel", "repeat", "interrupt"):
        raise ValueError("未知 OTA 执行方式")
    if flow in ("repeat", "interrupt"):
        if len(row["commands"]) != 2 or not PERCENT.fullmatch(row["trigger"]):
            raise ValueError("需要两条指令和合法的传输进度触发值")
    commands = []
    for index, spec in enumerate(row["commands"]):
        check_keys(spec, ("template", "mock", "expect"),
                   ("override", "delete", "match", "timeout", "reuse_task_id", "assertions",
                    "group", "device_expect"))
        target = spec["template"]
        if target not in ("SM02", "SC02") or spec["expect"] not in EXPECT:
            raise ValueError("仅支持 SM02、SC02 及已定义的 OTA 预期")
        device = env[target]
        grouped = spec.get("group", False)
        if type(grouped) is not bool:
            raise ValueError("group 需要布尔值")
        if grouped:
            group = device.get("macs")
            if not isinstance(group, list) or not 2 <= len(group) <= 5:
                raise ValueError("组升级需要 2～5 台同型号设备")
            if "device" in spec.get("override", {}) or "device" in spec.get("delete", []):
                raise ValueError("group 只使用该型号配置下的 macs")
            spec = dict(spec, override=dict(spec.get("override", {}),
                                            device=[{"mac": normalize_mac(x)} for x in group]))
            mac = normalize_mac(group[0])
        else:
            mac = normalize_mac(device["mac"])
        url = device["url"]
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username
                or parts.password or (live and parts.hostname.endswith(".invalid"))):
            raise ValueError(f"请设置 {target} 的有效固件 URL")
        variables = dict(taskId=str(uuid4()), usbmac=usbmac, mac=mac, url=url)
        if spec["expect"] == "device_failure":
            absent = normalize_mac(env["absent_mac"])
            if absent in {normalize_mac(env[t]["mac"]) for t in ("SM02", "SC02") if env.get(t, {}).get("mac")}:
                raise ValueError("不存在的 MAC 不能与测试设备相同")
            variables["absent_mac"] = absent
        if spec.get("reuse_task_id"):
            if flow != "repeat" or index != 1:
                raise ValueError("只能在重复场景复用第一条任务编号")
            variables["taskId"] = commands[0]["request"]["payload"]["taskId"]
        cmd = build_command(source["templates"][target], spec, variables)
        req = cmd["request"]
        payload = req["payload"]
        devices = payload.get("device")
        if isinstance(devices, list) and len(devices) > 1:
            if len(devices) > 5 or (live and not grouped):
                raise ValueError("多设备实机升级必须使用 group，最多 5 台")
            if any(not isinstance(d, dict) or set(d) != {"mac"} for d in devices):
                raise ValueError("同类设备列表中的每项只能包含 mac")
            macs = [normalize_mac(d["mac"]) for d in devices]
            if len(set(macs)) != len(macs) or payload.get("target") != target:
                raise ValueError("设备 MAC 重复或目标型号不符")
            cmd["response_macs"] = macs
        if "device_expect" in spec:
            expected = spec["device_expect"]
            if not isinstance(expected, dict) or not cmd.get("response_macs"):
                raise ValueError("device_expect 仅适用于多设备任务")
            cmd["device_expect"] = {normalize_mac(k): v for k, v in expected.items()}
            if (not cmd["device_expect"].keys() <= set(cmd["response_macs"]) or
                    any(v not in EXPECT for v in expected.values())):
                raise ValueError("device_expect 地址或期望错误")
        if (req["topic"] != f"VS/DOWNLINK/GE/OTA/{usbmac}"
                or req["response_topic"] != f"VS/UPLINK/GE/OTA/RSP/{usbmac}"):
            raise ValueError("OTA Topic 与网关不符")
        if live:
            if "taskId" in spec.get("override", {}):
                raise ValueError("实机 taskId 必须来自当前场景")
            if payload.get("target", target) != target or payload.get("usbmac", usbmac) != usbmac:
                raise ValueError("实机目标与本地配置不符")
            if payload.get("url", url) not in (url, BAD_URL):
                raise ValueError("实机固件必须来自本地配置")
            if "device" in payload and not grouped:
                devices = payload["device"]
                if not isinstance(devices, list) or len(devices) != 1:
                    raise ValueError("每条实机指令仅允许一个目标")
                addr = devices[0]["mac"]
                try:
                    valid = normalize_mac(addr)
                except ValueError:
                    if spec["expect"] != "rejected":
                        raise
                else:
                    if valid not in (mac, variables.get("absent_mac")):
                        raise ValueError("目标设备不在本地配置中")
        if "assertions" in spec:
            validate_rules(spec["assertions"])
        commands.append(dict(cmd, expect=spec["expect"], mock=spec["mock"],
                             assertions=spec.get("assertions", []), usbmac=usbmac))
    if flow == "parallel":
        addresses = [normalize_mac(c["request"]["payload"]["device"][0]["mac"]) for c in commands]
        if len(set(addresses)) != len(addresses):
            raise ValueError("多设备场景需要不同的目标设备")
    return commands


def percent(data, key):
    value = data.get(key)
    if not isinstance(value, str) or not PERCENT.fullmatch(value):
        raise ValueError(f"{key} 必须为 0% ～ 100% 的整十百分比字符串")
    return int(value[:-1])


def inspect_messages(command, messages):
    """返回响应表示的实际结果。无可靠归属的响应由上层独立标记。"""
    payload = command["request"]["payload"]
    previous = {}
    for index, data in enumerate(messages):
        final = data.get("msgType") == "result"
        if data.get("msgType") not in ("progress", "result") or final != (index == len(messages) - 1):
            raise ValueError("msgType 非法或缺少最终 result 消息")
        if final and data.get("result") not in ("0", "1"):
            raise ValueError("最终 result 必须为字符串 0 或 1")
        if not final and "result" in data:
            raise ValueError("progress 不应携带 result")
        if "taskId" in payload and data.get("taskId") != payload["taskId"]:
            raise ValueError("taskId 不一致")
        if data.get("usbmac") != command["usbmac"]:
            raise ValueError("usbmac 不一致")
        if data.get("target") == "":
            if index or not final or data["result"] != "0":
                raise ValueError("空 target 仅允许未启动的错误结果")
            return "rejected"
        if data.get("target") not in ("SM02", "SC02") or data["target"] != payload.get("target"):
            raise ValueError("target 不一致")
        devices = payload.get("device")
        if not devices or normalize_mac(data.get("mac")) != normalize_mac(devices[0].get("mac")):
            raise ValueError("mac 不一致")
        download = percent(data, "downloadPercent")
        transfer = "transferPercent" in data
        if transfer and download != 100:
            raise ValueError("下载未完成就出现传输进度")
        if not transfer and "transferPercent" in previous:
            raise ValueError("进入传输阶段后缺少 transferPercent")
        for field in ("downloadPercent", "transferPercent"):
            if field not in data:
                continue
            value = percent(data, field)
            if final and data["result"] == "0" and field in previous and previous[field] != value:
                raise ValueError(f"失败结果未保留最后的 {field}")
            previous[field] = value
    if not messages:
        raise ValueError("缺少 OTA 响应")
    if messages[-1]["result"] == "1":
        if previous.get("downloadPercent") != 100 or previous.get("transferPercent") != 100:
            raise ValueError("成功结果要求下载和传输同时达到 100%")
        return "success"
    return "transfer_failure" if "transferPercent" in previous else "download_failure"


def evaluate(command, task):
    if task.device_finals:
        if task.final and task.final.get("target") == "":
            return dict(status="FAIL", reason="多设备指令整体被拒绝", business="FAILED")
        devices = {}
        for mac, final in task.device_finals.items():
            responses = [e for e in task.responses if e.get("device") == mac]
            if final is None:
                devices[mac] = dict(status=task.status, reason=task.reason, business="UNKNOWN")
                continue
            payload = dict(task.payload, device=[{"mac": mac}])
            single = replace(task, payload=payload, responses=responses, final=final,
                             device_finals={}, status="RECEIVED")
            expected = command.get("device_expect", {}).get(mac, command["expect"])
            devices[mac] = evaluate(dict(command, expect=expected,
                                         request=dict(command["request"], payload=payload)), single)
        status = task.status
        if status == "RECEIVED":
            status = next((s for s in ("FAIL", "UNVERIFIED") if any(
                v["status"] == s for v in devices.values())), "PASS")
        outcomes = {v["business"] for v in devices.values()}
        failures = [f"{mac} {v['reason']}" for mac, v in devices.items() if v["status"] != "PASS"]
        return dict(status=status, devices=devices, outcome="group",
                    reason="；".join(failures) or task.reason,
                    business=next(iter(outcomes)) if len(outcomes) == 1 else "MIXED")
    if task.status != "RECEIVED":
        return dict(status=task.status, reason=task.reason, business="UNKNOWN")
    expected = command["expect"]
    try:
        actual = inspect_messages(command, [e["payload"] for e in task.responses])
        for rule in command["assertions"]:
            if not check_rule(rule, task.payload, task.final):
                raise ValueError(f"{rule['field']} {rule['op']} 断言失败")
    except ValueError as exc:
        return dict(status="FAIL", reason=str(exc), business="UNKNOWN")
    status, reason = "PASS", ""
    if expected == "observe" or "taskId" not in task.payload:
        status, reason = "UNVERIFIED", "重复请求策略未定义或缺少 taskId，保留报文待确认"
    elif actual != expected and not (expected == "device_failure" and actual == "transfer_failure"):
        status, reason = "FAIL", f"预期 {expected}，实际 {actual}"
    return dict(status=status, reason=reason, outcome=actual,
                business="SUCCESS" if actual == "success" else "FAILED")
