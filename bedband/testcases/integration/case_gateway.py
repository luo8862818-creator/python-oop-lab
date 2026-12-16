"""真实网关测试，所有设备和通道共用一次采集窗口。"""
import os

import pytest

from bedband.config_loader import DEFAULT, broadcast_only, load_config, sleep_only
from bedband.mqtt.message_collector import Collector
from bedband.mqtt.mqtt_client import capture
from bedband.report.report_generator import write_report
from bedband.validators.gateway import evaluate


@pytest.mark.integration
def test_gateway(capsys, pytestconfig):
    only_broadcast = pytestconfig.getoption("--live-broadcast")
    seconds = pytestconfig.getoption("--broadcast-seconds")
    sleep = pytestconfig.getoption("--live-sleep")
    sleep_seconds = pytestconfig.getoption("--sleep-seconds")
    sleep_mac = pytestconfig.getoption("--sleep-mac")
    if sleep and only_broadcast:
        raise pytest.UsageError("--live-sleep 和 --live-broadcast 请分开使用")
    if not sleep and (sleep_seconds is not None or sleep_mac is not None):
        raise pytest.UsageError("--sleep-seconds 和 --sleep-mac 仅用于 --live-sleep")
    if seconds is not None and not only_broadcast:
        raise pytest.UsageError("--broadcast-seconds 需要与 --live-broadcast 一起使用")
    if not (only_broadcast or sleep) and os.getenv("BEDBAND_LIVE") != "1":
        pytest.skip("广播用 --live-broadcast，睡眠同步用 --live-sleep，完整流程请设 BEDBAND_LIVE=1")
    config = load_config(os.getenv("BEDBAND_CONFIG", DEFAULT), live=True)
    if only_broadcast:
        broadcast_only(config, seconds)
    elif sleep:
        sleep_only(config, sleep_seconds, sleep_mac)
    collector = Collector(config)
    try:
        with capsys.disabled():
            capture(collector, progress=True)
    except KeyboardInterrupt:
        collector.stop_reason = "手动停止"
        with capsys.disabled():
            print("\n收到 Ctrl+C，正在保存已采集的数据和报告，请稍候。", flush=True)
        raise
    except Exception as exc:
        collector.stop_reason = "采集异常"
        collector.error(f"采集异常 {type(exc).__name__}")
        raise
    finally:
        result = evaluate(collector)
        with capsys.disabled():
            path = write_report(result, config)
            if path:
                print(f"完整报告 {path}")
    if result["status"] == "UNVERIFIED":
        pytest.skip("必测项缺少观测证据，详见床带报告")
    assert result["status"] == "PASS", result["failures"]
