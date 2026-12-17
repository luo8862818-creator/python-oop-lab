"""单一用例目录和执行入口，专项场景仍由原 pytest 用例负责。"""
import argparse
import os
import re
import subprocess
import sys
from time import time

from . import config_set, effects
from .config_loader import ROOT, load_config
from .console import Console, compact, detail, emit
from .mqtt.session import MqttSession
from .protocol import ota
from .report.report_generator import write_report
from .workflow import Workflow, expanded_steps, load_flows
from .yaml_cases import case_rows


def catalog():
    cases = {}
    for kind, rows in (("yaml", case_rows()), ("workflow", load_flows()), ("ota", ota.scenarios()),
                       ("config_set", config_set.scenarios()), ("effects", effects.scenarios())):
        for key, row in rows.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", key) or key in cases:
                raise ValueError(f"重复或无效编号 {key}")
            cases[key] = kind, row
    return cases


def as_flow(row):
    if "steps" in row:
        return row
    spec = {k: v for k, v in row.items() if k not in ("id", "name")}
    return dict(id=row["id"], name=row["name"], steps=[
        {"publish": dict(spec, **{"as": "query"})}, {"wait_response": {"task": "query"}}])


def run_live(row, allowed):
    flow = as_flow(row)
    for step in expanded_steps(flow["steps"]):
        specs = step.get("parallel", [step["publish"]] if "publish" in step else [])
        if any(s["template"] in ("SM02", "SC02", "config_set") for s in specs):
            raise ValueError("本流程含专项操作，请使用 OTA 或 SET 专项编号")
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        raise ValueError(f"请检查 gateway/config/gateway.yaml 和 MQTT 环境变量 ({type(exc).__name__})") from None
    detail(f"实机 · {row['id']} · {row['name']} · {config['gateway']['usbmac']}")
    session = MqttSession(config["mqtt"], notify=Console())

    def confirm(prompt):
        try:
            return input("请输入 YES 确认继续：").strip() == "YES"
        except (OSError, EOFError):
            return False

    started = time()
    result = dict(mode="LIVE", status="UNVERIFIED", reason="执行中断", business="UNKNOWN")
    try:
        result = Workflow(session, live_config=config, allowed=allowed, manual=confirm).run(flow)
    finally:
        session.close()
        result.update(started_at=started, gateway=config["gateway"]["usbmac"])
        path = write_report(row["id"], result, session.records((0, 0)), ROOT / "reports/live")
        detail(f"{result['status']} {result['reason']} · {path}")
        detail(f'allure serve --host 127.0.0.1 "{path / "allure-results"}"')
    return int(result["status"] != "PASS")


def run_pytest(node, *flags):
    cmd = [sys.executable, "-X", "utf8", "-m", "pytest", "-c", "gateway/pytest.ini",
           "gateway/testcases/" + node, "-q", "-rs", *flags]
    if compact():
        cmd.extend(["-qq", "--tb=line", "--no-header", "--no-summary"])
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    return subprocess.call(cmd, cwd=ROOT.parent, env=env)


def main(argv=None):
    if (sys.argv[1:] if argv is None else argv) == ["--menu"]:
        from .menu import run
        return run()
    parser = argparse.ArgumentParser(description="USB 蓝牙网关测试，默认离线", allow_abbrev=False)
    parser.epilog = "使用 --menu 单独打开中文数字菜单"
    parser.add_argument("--list", action="store_true", help="列出用例编号和名称")
    parser.add_argument("--case", action="append", metavar="ID", help="精确选择一个编号")
    parser.add_argument("--live", action="store_true", help="连接本地配置的真实网关")
    parser.add_argument("--ota", action="store_true", help="允许所选 OTA 场景升级")
    parser.add_argument("--set", action="store_true", help="允许配置修改和恢复")
    parser.add_argument("--reboot", action="store_true", help="允许持久化场景重启")
    parser.add_argument("--allow-command", metavar="NAME", help="允许指定自定义下行指令，如 CONNECT")
    args = parser.parse_args(argv)
    try:
        flags = (args.ota, args.set, args.reboot, args.allow_command is not None)
        if not args.live and any(flags):
            raise ValueError("实机授权开关必须搭配 --live 和一个 --case")
        if args.list:
            if args.live or args.case:
                raise ValueError("--list 请单独使用")
            for key, (kind, row) in catalog().items():
                emit(f"{key:16} {kind:12} {row['name']}")
            return 0
        if not args.live and not args.case:
            return run_pytest("unit")
        cases = catalog()
        if not args.case or len(args.case) != 1 or args.case[0] not in cases:
            raise ValueError("请用 --case 指定一个有效编号，--list 可查看全部编号")
        key = args.case[0]
        kind, row = cases[key]
        if not args.live:
            test = {"yaml": "yaml", "workflow": "flow", "config_set": "config_set",
                    "ota": "ota_yaml", "effects": "effect"}[kind]
            return run_pytest(f"unit/case_{kind}.py::test_{test}[{key}]", "-s")
        reboot = kind == "effects" and row["kind"] == "reboot"
        if flags[:3] != (kind == "ota", kind in ("config_set", "effects"), reboot):
            raise ValueError("实机 OTA 需 --ota，SET 和 EFFECT 需 --set，重启另加 --reboot，不能混用")
        if kind in ("workflow", "yaml"):
            return run_live(row, args.allow_command)
        if args.allow_command is not None:
            raise ValueError("专项操作不接受 --allow-command")
        file, options = {
            "ota": ("ota", ["--live-ota", "--ota-case"]),
            "config_set": ("set", ["--live-config-set", "--config-case"]),
            "effects": ("effects", ["--live-config-set", "--effect-case"]),
        }[kind]
        return run_pytest(f"integration/case_live_{file}.py", "-s", *options, key,
                          *(["--live-reboot"] if reboot else []))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
