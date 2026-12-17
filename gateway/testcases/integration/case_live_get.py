from time import monotonic

import pytest

from gateway.protocol.config import run_get
from gateway.report.report_generator import write_report


@pytest.mark.integration
def test_live_config_get(mqtt_session):
    session, config, console = mqtt_session
    mac = config["gateway"]["usbmac"]
    timeout = config["response_timeout_seconds"]
    mark = session.mark()
    start = monotonic()
    console.case("GW-LIVE-001", "查询网关配置", mac, timeout)
    result = dict(status="ERROR", business="UNKNOWN", reason="测试异常退出")
    try:
        result = run_get(session, mac, timeout, shared=True)
    except KeyboardInterrupt:
        result = dict(status="UNVERIFIED", business="UNKNOWN", reason="人工停止")
        raise
    finally:
        console.finish(result, monotonic() - start)
        path = write_report("GW-LIVE-001", dict(result, mode="LIVE"), session.records(mark))
        print(f"网关测试报告 {path}")
    status = result["status"]
    if status == "UNVERIFIED":
        pytest.skip(f"{status} {result['reason']}")
    if status != "PASS":
        pytest.fail(f"{status} {result['reason']}", pytrace=False)
