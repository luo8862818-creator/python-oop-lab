"""只有本文件的显式单场景入口可以连接真实 Broker 发送 OTA。"""
import pytest

from gateway.config_loader import ROOT, load_config
from gateway.console import Console, detail
from gateway.mqtt.session import MqttSession
from gateway.ota_runner import run_ota
from gateway.protocol.ota import prepare, select_live
from gateway.report.report_generator import write_report


def manual(action):
    prompt = ("请在测试环境中断外设传输，完成后输入 YES：" if action == "interrupt"
              else "请确认外设已恢复且允许再次升级，输入 YES 继续：")
    try:
        return input(prompt).strip() == "YES"
    except (EOFError, OSError):
        return False


@pytest.mark.integration
def test_live_ota(request):
    cfg = request.config
    try:
        row = select_live(cfg.getoption("--live-ota"), cfg.getoption("--ota-case"),
                          hasattr(cfg, "workerinput"))
    except ValueError as exc:
        pytest.fail(str(exc), pytrace=False)
    if row is None:
        pytest.skip("未启用 --live-ota")
    if cfg.getoption("--live-config-set") or cfg.getoption("--live-reboot") or cfg.getoption("--effect-case"):
        pytest.fail("请将实机 OTA 与配置修改分开运行", pytrace=False)
    case_id = row["id"]
    if row.get("flow") == "interrupt" and cfg.getoption("capture") != "no":
        pytest.skip("BLOCKED 人工干预用例需要 -s")
    try:
        config = load_config()
        commands = prepare(row, config)
    except (OSError, KeyError, AssertionError, TypeError, ValueError, AttributeError) as exc:
        pytest.skip(f"BLOCKED 请检查本地 gateway.yaml 的 Broker、ota 设备和固件配置 ({type(exc).__name__})")
    console = Console()
    console.case(case_id, "真实 OTA · " + row["name"], config["gateway"]["usbmac"], commands[0]["timeout"])
    session = MqttSession(config["mqtt"], notify=console)
    result = dict(status="ERROR", reason="异常停止", business="UNKNOWN", command="OTA")
    actions = []

    def confirm(action):
        accepted = manual(action)
        actions.append(dict(action=action, confirmed=accepted))
        return accepted

    try:
        result = run_ota(session, row, commands, intervention=confirm)
    except KeyboardInterrupt:
        result.update(status="UNVERIFIED", reason="手动停止，网关可能仍在升级")
        raise
    finally:
        session.close()
        result.update(mode="LIVE", interventions=actions)
        path = write_report(case_id, result, session.records((0, 0)), ROOT / "reports/ota")
        detail(f"真实 OTA {case_id} · {result['status']} · {path}")
    if result["status"] in ("BLOCKED", "UNVERIFIED"):
        pytest.skip(result["reason"])
    if result["status"] != "PASS":
        pytest.fail(f"{result['status']} {result['reason']}", pytrace=False)
