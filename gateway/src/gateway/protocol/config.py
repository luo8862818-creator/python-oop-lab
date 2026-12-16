"""USB 蓝牙网关 V1.6 §3.1.6–3.1.7。"""
from uuid import uuid4

from bedband.protocol.mac_utils import normalize_mac
from utils.assertions import assert_value

from ..mqtt.executor import TransportError

FIELDS = {
    "model": str, "version": str, "mqtt_server": dict, "wifi_server": dict,
    "filter_rssi": int, "scan_report_time": int, "conn_queue_timeout": int,
    "auto_reset_time": int, "env_report_enable": int, "env_report_interval": int,
    "net_log_enable": int, "net_log_level": int, "scan_after_conn_enable": int,
    "scan_duty_after_conn": int, "auto_reboot_enable": int,
}
RANGES = {"filter_rssi": (0, 100), "env_report_enable": (0, 1),
          "net_log_enable": (0, 1), "net_log_level": (0, 3),
          "scan_after_conn_enable": (0, 1), "scan_duty_after_conn": (1, 50)}


def diagnostics(data):
    notes = {}
    for key, expected in FIELDS.items():
        if key == "wifi_server" and data.get("model") == "VS-GE03-03" and key not in data:
            continue
        if key not in data:
            notes[key] = "UNVERIFIED 未返回"
        elif type(data[key]) is not expected:
            notes[key] = f"WARNING 期望 {expected.__name__}，实际 {type(data[key]).__name__}"
        elif key in RANGES:
            low, high = RANGES[key]
            if not low <= data[key] <= high:
                notes[key] = f"WARNING 超出 {low}～{high}"
    for key in ("sm02_filter_mask", "sc02_filter_mask"):
        actual = type(data[key]).__name__ if key in data else "未返回"
        notes[key] = f"UNVERIFIED 字段表与示例类型冲突，实际 {actual}"
    return notes


def evaluate(task):
    if task.status != "RECEIVED":
        return dict(status=task.status, reason=task.reason, business="UNKNOWN")
    data = task.final
    result = dict(status="FAIL", business="UNKNOWN", reason="", differences=diagnostics(data))
    for key, expected in task.payload.items():
        if key not in data or type(data[key]) is not str or data[key] != expected:
            return dict(result, reason=f"{key} 缺失、类型错误或与请求不一致")
    if "result" not in data:
        return dict(result, reason="缺少 result")
    if type(data["result"]) is not int:
        return dict(result, reason="result 必须为整数")
    if data["result"] == 0:
        return dict(result, business="FAILED", reason="网关返回配置失败 result=0")
    try:
        assert_value(data["result"], "==", 1)
    except AssertionError:
        return dict(result, reason="result 超出协议范围")
    return dict(result, status="PASS", business="SUCCESS")


def run_get(executor, usbmac, timeout, *, shared=False):
    mac = normalize_mac(usbmac)
    topic = f"VS/DOWNLINK/GE/CONFIG/{mac}"
    response = f"VS/UPLINK/GE/CONFIG/RSP/{mac}"
    match = dict(taskId=str(uuid4()), usbmac=mac)
    payload = dict(match, action="get")
    request = dict(topic=topic, response_topic=response, payload=payload)
    mark = executor.mark() if shared else None
    try:
        executor.connect()
        executor.subscribe(response)
        task = executor.publish(**request, match=match, timeout=timeout)
        executor.wait_response(task)
        result = evaluate(task)
        if task.status == "TIMEOUT":
            records = executor.records(mark) if shared else executor
            abnormal = [event["kind"] for event in records.events
                        if event["topic"] == response and event["kind"] in ("INVALID_FIELD", "MALFORMED")]
            if abnormal:
                result["reason"] += f"，收到 {len(abnormal)} 条无法关联的异常报文，请检查消息流水"
    except TransportError as exc:
        result = dict(status="ERROR", business="UNKNOWN", reason=str(exc))
    finally:
        if not shared:
            executor.close()
    return dict(result, request=request)
