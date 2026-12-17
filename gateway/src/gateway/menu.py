"""Windows 数字菜单。执行仍由统一入口负责。"""
import json
import os
import subprocess

from bedband.report.allure_report import serve
from .report.report_generator import results_for
from . import cli
from .config_loader import DEFAULT, ROOT, load_config
from .console import emit

HOME = ["实机查询网关配置（只读）", "实机修改 RSSI，回读并恢复原值",
        "更多实机操作", "打开最新 Allure 实机报告", "查看历史 Allure 实机报告", "编辑本机配置",
        "专项测试 29 项（OTA / 配置 / 蓝牙睡眠 / 本地预检）"]
GROUPS = {"查询配置": "GET", "修改配置": "SET", "验证配置生效与重启": "EFFECT",
          "连接或断开外设": "CONNECT", "多步骤查询": "FLOW", "OTA 固件升级": "OTA"}


def category(kind, row):
    if kind == "yaml":
        return {"config_get": "GET", "connect_sm02": "CONNECT"}.get(row["template"], "OTHER")
    return {"config_set": "SET", "effects": "EFFECT", "workflow": "FLOW", "ota": "OTA"}[kind]


def live_mode(kind, row):
    if kind not in ("workflow", "yaml"):
        return category(kind, row)
    mode = None
    for step in cli.expanded_steps(cli.as_flow(row)["steps"]):
        for spec in step.get("parallel", [step["publish"]] if "publish" in step else []):
            if spec.get("mock") in ("silence", "disconnect"):
                return None
            if spec["template"] == "connect_sm02":
                mode = "CONNECT"
            elif spec["template"] == "config_get":
                override = spec.get("override", {})
                if (override.get("action", "get") != "get" or set(override) - {"taskId", "action"}
                        or set(spec.get("delete", [])) - {"taskId"}):
                    return None
                mode = mode or "GET"
            else:
                return None
    return mode


def choose(title, options, back="返回"):
    emit(f"\n===== {title} =====")
    for i, label in enumerate(options, 1):
        emit(f"  {i}. {label}")
    emit(f"  0. {back}")
    while True:
        key = input("输入数字后按回车 > ").strip()
        if key == "0":
            return None
        if key.isdecimal() and len(key) <= 4 and 1 <= int(key) <= len(options):
            return int(key) - 1
        emit("请输入上面列出的数字。")


def select_case(cases):
    while True:
        group = choose("实机 · 选择类别", list(GROUPS))
        if group is None:
            return
        prefix = list(GROUPS.values())[group]
        keys = [k for k, (kind, row) in cases.items() if category(kind, row) == prefix
                and live_mode(kind, row)]
        if not keys:
            emit("该类别暂无用例。")
            continue
        index = choose("实机 · 选择操作", [f"{k}  {cases[k][1]['name']}" for k in keys])
        if index is not None:
            return keys[index]


def live_args(key, kind, row, config):
    args = ["--live", "--case", key]
    emit(f"实机网关 {config['gateway']['usbmac']}   {key}  {row['name']}")
    mode = live_mode(kind, row)
    if mode == "GET":
        return args
    if kind in ("config_set", "effects"):
        args.append("--set")
        if kind == "config_set":
            for field, value in row["override"].items():
                if field not in row.get("delete", []):
                    emit(f"将设置 {field} = {value!r}")
            if row.get("delete"):
                emit("请求中省略 " + "、".join(row["delete"]))
        if row.get("kind") == "reboot":
            args.append("--reboot")
            emit("将重启真实网关，连接会暂时中断。")
        emit("将修改真实配置，结束时尝试恢复。请勿关窗，等待恢复验证。")
    elif kind == "ota":
        args.append("--ota")
        emit(f"将执行真实固件升级场景，共 {len(row['commands'])} 条指令，不能自动回退。")
        for cmd in row["commands"]:
            target = cmd["template"]
            device = config.get("ota", {}).get(target, {})
            emit(f"{target} 本地配置外设 {device.get('macs' if cmd.get('group') else 'mac') or '未填写'}")
        emit("请核对固件和目标设备。异常场景可能覆盖目标或重复下发。")
    elif mode == "CONNECT":
        args.extend(["--allow-command", "CONNECT"])
        emit(f"会改变外设连接状态，外设 {config['gateway'].get('mac') or '未填写'}")
    else:
        raise ValueError("该用例尚未开放实机菜单")
    if input("输入 1 确认执行，其他输入取消 > ").strip() == "1":
        return args
    emit("已取消，未发送指令。")


def reports():
    root = ROOT / "reports"
    return set(root.glob("*/report.json")) | set(root.glob("*/*/report.json"))


def live_reports(paths):
    for path in sorted(paths, key=lambda p: p.parent.name, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and (data.get("mode") == "LIVE" or
                                       ("mode" not in data and data.get("case_id") == "GW-LIVE-001")):
            data["mode"] = "LIVE"
            yield path, data


def show_reports(latest=False):
    entries = list(live_reports(reports()))
    if not entries:
        emit("还没有实机报告。")
        return
    index = 0 if latest else choose("实机报告 · 最新在前", [
        f"{p.parent.name[:19]}  {d.get('case_id')}  {d.get('status')}" for p, d in entries])
    if index is not None:
        serve(results_for(*entries[index]))


def execute(key, cases):
    kind, row = cases[key]
    args = live_args(key, kind, row, load_config())
    if not args:
        return
    before = reports()
    previous = os.environ.get("GATEWAY_COMPACT")
    os.environ["GATEWAY_COMPACT"] = "1"
    try:
        code = cli.main(args)
    finally:
        if previous is None:
            os.environ.pop("GATEWAY_COMPACT", None)
        else:
            os.environ["GATEWAY_COMPACT"] = previous
    for path, data in live_reports(reports() - before):
        if data.get("case_id") != key:
            continue
        status = {"PASS": "通过", "FAIL": "失败", "ERROR": "异常", "TIMEOUT": "超时",
                  "BLOCKED": "条件不具备", "UNVERIFIED": "未确认"}.get(data["status"], data["status"])
        emit(f"实机结果  {status}")
        if data.get("reason"):
            emit(data["reason"])
        if "restore" in data:
            emit({"VERIFIED": "已验证恢复原配置", "NOT_NEEDED": "无需恢复"}.get(
                data["restore"], "警告：未确认恢复，请先检查网关配置！"))
        if input("输入 1 打开本次报告，直接回车返回首页 > ").strip() == "1":
            serve(results_for(path, data))
        return
    emit(f"未找到本次实机报告，请查看上方提示。退出码 {code}")


def run():
    while True:
        try:
            index = choose("USB 蓝牙网关 · 实机", HOME, "退出")
            if index is None:
                return 0
            if index == 6:
                from .special import menu
                menu(choose)
            elif index in (3, 4):
                show_reports(latest=index == 3)
            elif index == 5:
                if not DEFAULT.exists():
                    sample = (ROOT / "config/gateway.example.yaml").read_bytes()
                    with DEFAULT.open("xb") as stream:
                        stream.write(sample)
                subprocess.run(["notepad.exe", str(DEFAULT)], check=False)
            else:
                cases = cli.catalog()
                key = ("GET-001", "SET-001")[index] if index < 2 else select_case(cases)
                if key:
                    execute(key, cases)
        except (EOFError, KeyboardInterrupt):
            return 0
        except SystemExit as exc:
            emit(f"执行未完成，退出码 {exc.code}，请检查上方提示。")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            emit(f"请检查 gateway/config/gateway.yaml 和用例文件。{exc}")
