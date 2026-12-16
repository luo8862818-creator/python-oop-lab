"""单一显式 SET 场景。先持久化原值，再下发，最后核查恢复状态。"""
import pytest

from gateway.config_loader import ROOT, load_config
from gateway.config_set import ConfigSet, save_backup, select_live
from gateway.console import Console, detail
from gateway.mqtt.session import MqttSession
from gateway.report.report_generator import write_report


@pytest.mark.integration
def test_live_config_set(request):
    cfg = request.config
    if cfg.getoption("--effect-case") or cfg.getoption("--live-reboot"):
        pytest.skip("配置生效和重启使用独立入口")
    try:
        row = select_live(cfg.getoption("--live-config-set"), cfg.getoption("--config-case"),
                          hasattr(cfg, "workerinput"))
    except ValueError as exc:
        pytest.fail(str(exc), pytrace=False)
    if row is None:
        pytest.skip("未启用 --live-config-set")
    if cfg.getoption("--live-ota"):
        pytest.fail("请将实机 OTA 与配置修改分开运行", pytrace=False)
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        pytest.skip(f"BLOCKED 请检查 gateway.yaml 和环境变量 ({type(exc).__name__})")
    console = Console()
    session = MqttSession(config["mqtt"], notify=console)
    case = ConfigSet(session, row, config["gateway"]["usbmac"], config["response_timeout_seconds"],
                     save_original=save_backup)
    console.case(row["id"], "真实配置修改 · " + row["name"], case.mac, case.timeout)
    try:
        result = case.run()
    finally:
        session.close()
        case.report["mode"] = "LIVE"
        path = write_report(row["id"], case.report, session.records((0, 0)), ROOT / "reports/config")
        detail(f"原始配置恢复 {case.report['restore']} · {path}")
    if result["status"] in ("BLOCKED", "UNVERIFIED"):
        pytest.skip(result["reason"])
    if result["status"] != "PASS":
        pytest.fail(f"{result['status']} {result['reason']}", pytrace=False)
