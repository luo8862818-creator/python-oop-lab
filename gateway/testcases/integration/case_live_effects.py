"""仅限显式选择的单个生效场景；重启还需要独立开关。"""
import pytest

from gateway.config_loader import ROOT, load_config
from gateway.config_set import save_backup
from gateway.console import Console, detail
from gateway.effects import EffectCase, select_live
from gateway.mqtt.session import MqttSession
from gateway.report.report_generator import write_report


@pytest.mark.integration
def test_live_effect(request):
    cfg = request.config
    try:
        row = select_live(cfg.getoption("--effect-case"),
                          allow_set=cfg.getoption("--live-config-set"),
                          allow_reboot=cfg.getoption("--live-reboot"),
                          worker=hasattr(cfg, "workerinput"),
                          conflict=any(cfg.getoption(k) for k in
                                       ("--config-case", "--live-ota", "--live-config-get")))
    except ValueError as exc:
        pytest.fail(str(exc), pytrace=False)
    if row is None:
        pytest.skip("未选择 --effect-case")
    console = Console()
    try:
        config = load_config()
        session = MqttSession(config["mqtt"], notify=console)
        case = EffectCase(session, row, config["gateway"]["usbmac"], config["response_timeout_seconds"],
                          devices=config.get("effects", {}), allow_reboot=cfg.getoption("--live-reboot"),
                          save_original=save_backup)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        pytest.skip(f"BLOCKED 请检查本地 MQTT、观测设备和用例配置 ({type(exc).__name__})")
    console.case(row["id"], "真实配置修改 · " + row["name"], case.mac, case.timeout)
    try:
        result = case.run()
    finally:
        session.close()
        case.report["mode"] = "LIVE"
        path = write_report(row["id"], case.report, session.records((0, 0)), ROOT / "reports/effects")
        detail(f"恢复状态 {case.report['restore']} · {path}")
    if result["status"] in ("UNVERIFIED", "BLOCKED"):
        pytest.skip(result["reason"])
    if result["status"] != "PASS":
        pytest.fail(f"{result['status']} {result['reason']}", pytrace=False)
