import pytest

from gateway.config_loader import load_config
from gateway.console import Console
from gateway.mqtt.executor import Executor
from gateway.mqtt.session import MqttSession
from gateway.report.report_generator import write_report


def pytest_addoption(parser):
    parser.getgroup("gateway").addoption("--live-config-get", action="store_true",
                                         help="向本地配置的测试网关发送一次 CONFIG GET")
    group = parser.getgroup("gateway")
    group.addoption("--live-config-set", action="store_true", help="允许真实 CONFIG SET 和恢复")
    group.addoption("--config-case", action="append", metavar="ID", help="指定唯一 SET 场景")
    group.addoption("--effect-case", action="append", metavar="ID", help="指定唯一配置生效场景")
    group.addoption("--live-reboot", action="store_true", help="仅允许持久化用例执行一次 reboot")
    group.addoption("--live-ota", action="store_true", help="允许真实升级，须同时选择一个 OTA 编号")
    group.addoption("--ota-case", metavar="ID", action="append", help="仅运行一个指定的 OTA 场景")


@pytest.fixture(scope="session")
def mqtt_session(request):
    if not request.config.getoption("--live-config-get"):
        pytest.skip("未启用 --live-config-get")
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        result = dict(mode="LIVE", status="BLOCKED", business="UNKNOWN",
                      reason=f"检查本地配置和环境变量 ({type(exc).__name__})")
        path = write_report("GW-LIVE-001", result, Executor({}))
        pytest.skip(f"BLOCKED {result['reason']} {path}")
    console = Console()
    session = MqttSession(config["mqtt"], notify=console)
    try:
        yield session, config, console
    finally:
        session.close()
