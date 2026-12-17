import math
import os
from pathlib import Path
import re

import yaml

from .protocol.mac_utils import normalize_mac, target_mac

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "config/bedband.yaml"
EXAMPLE = ROOT / "config/bedband.example.yaml"
SLEEP_HISTORY = ROOT / "config/sleep_history.yaml"
CHANNELS = ("broadcast", "connected_data", "sleep_sync", "connect_response")
CONNECT_COMMAND = "VS/DOWNLINK/GE/CONNECT/{USBMAC}"


def _validate_keys(section, path, **groups):
    if not isinstance(section, dict):
        raise ValueError(f"{path} 必须为映射")
    keys = set()
    for kind, names in groups.items():
        for name in names.split():
            keys.add(name)
            key = f"{path}.{name}"
            if name not in section:
                raise ValueError(f"缺少 {key}")
            v = section[name]
            if kind.startswith("optional_") and v is None:
                continue
            if kind in ("seconds", "optional_seconds"):
                valid = type(v) in (float, int) and 0 <= v < math.inf
            elif kind in ("number", "optional_number"):
                valid = type(v) is int and v >= 0
            elif kind == "flags":
                valid = type(v) is bool
            elif kind == "codes":
                valid = isinstance(v, list) and all(type(i) is int and 0 <= i <= 255 for i in v)
            elif kind == "strings":
                valid = isinstance(v, list) and all(isinstance(i, str) and i for i in v)
            elif kind == "mapping":
                valid = isinstance(v, dict)
            else:
                valid = isinstance(v, str) and (kind == "env" or v.strip())
            if not valid:
                raise ValueError(f"{key} 配置无效")
    if set(section) - keys:
        raise ValueError(f"{path} 存在未知配置项 {set(section) - keys}")


def _validate_rules(c):
    b = c["broadcast_assertions"]
    _validate_keys(b, "broadcast_assertions",
                   flags="enabled require_all_devices_seen check_rssi check_advertisement_format "
                         "check_product_code check_device_mac",
                   number="expected_product_code", mapping="state sleep_stage",
                   optional_number="min_messages_per_device min_signal_quality",
                   optional_seconds="max_receive_gap_seconds")
    _validate_keys(b["state"], "state",
                   flags="enabled require_in_bed_state_seen require_out_of_bed_state_seen "
                         "require_sleep_state_seen check_state_transition",
                   codes="in_bed_codes out_of_bed_codes unknown_codes heavy_object_codes sleep_codes")
    codes = [i for k, v in b["state"].items() if k.endswith("_codes") for i in v]
    if len(codes) != len(set(codes)) or any(i > 15 for i in codes):
        raise ValueError("state 状态码冲突或越界")
    _validate_keys(b["sleep_stage"], "sleep_stage", flags="enabled", codes="allowed_values")
    if b["expected_product_code"] > 15 or any(n > 15 for n in b["sleep_stage"]["allowed_values"]):
        raise ValueError("广播产品或睡眠阶段超出四位编码范围")
    d = c["connected_data_assertions"]
    _validate_keys(d, "connected_data_assertions",
                   flags="enabled require_data_after_connection require_all_target_devices "
                         "check_bcg_packet_format check_packet_length check_in_bed_state check_sleep_stage",
                   optional_seconds="max_receive_gap_seconds", optional_number="min_signal_quality",
                   codes="allowed_sleep_stages", optional_text="ahi_byte_order")
    if d["ahi_byte_order"] not in (None, "big", "little"):
        raise ValueError("ahi_byte_order 必须为 null、big 或 little")
    for rules in (b, d):
        if rules["min_signal_quality"] is not None and rules["min_signal_quality"] > 100:
            raise ValueError("min_signal_quality 不得超过 100")
    s = c["sleep_sync_assertions"]
    _validate_keys(s, "sleep_sync_assertions", flags="enabled require_all_devices",
                   optional_number="min_completed_tasks_per_device", number="expected_conn_result",
                   text="expected_data_type", mapping="task pkg_seq is_end sync_result sync_data multi_device")
    _validate_keys(s["task"], "task", strings="group_by",
                   flags="require_task_id require_uuid4 check_task_id_consistency")
    if s["task"]["group_by"] != ["mac", "taskId"]:
        raise ValueError("group_by 必须按 mac + taskId 隔离任务")
    _validate_keys(s["pkg_seq"], "pkg_seq", number="expected_start",
                   flags="enabled check_continuous check_missing check_duplicate check_arrival_order")
    _validate_keys(s["is_end"], "is_end",
                   flags="enabled exactly_one_true must_be_last reject_data_after_end")
    _validate_keys(s["sync_result"], "sync_result", text="normal completed",
                   strings="failure_values", flags="require_complete")
    result = s["sync_result"]
    if len({result["normal"], result["completed"], *result["failure_values"]}) != len(result["failure_values"]) + 2:
        raise ValueError("sync_result 阶段配置冲突")
    _validate_keys(s["sync_data"], "sync_data", optional_number="min_items_per_task",
                   flags="check_count_matches_array require_nonempty_per_task allow_empty_packet validate_hex")
    _validate_keys(s["multi_device"], "multi_device",
                   flags="require_all_devices_completed require_overlapping_tasks")
    l = c["sleep_lifecycle_assertions"]
    _validate_keys(l, "sleep_lifecycle_assertions", flags="enabled", number="expected_sleep_status",
                   seconds="leave_bed_timeout_seconds sleep_notice_window_seconds post_notice_grace_seconds",
                   optional_seconds="max_observation_gap_seconds", text="timing_mode")
    if l["timing_mode"] not in ("observe", "strict"):
        raise ValueError("timing_mode 必须为 observe 或 strict")
    if l["expected_sleep_status"] > 15 or l["expected_sleep_status"] in b["state"]["out_of_bed_codes"]:
        raise ValueError("expected_sleep_status 非法或与离床码冲突")
    report = c["report"]
    report.setdefault("allure", report.pop("html", report.get("json", True)))
    _validate_keys(c["report"], "report", flags="console allure json save_raw_mqtt save_parsed_data "
                   "save_device_statistics save_failure_details")


def topics(config):
    usb = config["gateway"]["usbmac"]
    result = {}
    for name, item in config["mqtt"]["topics"].items():
        _validate_keys(item, name, flags="enabled", text="topic")
        pattern = item["topic"]
        topic = pattern.replace("{USBMAC}", usb)
        # 仅 --live-sleep 在内存中加入协议 §3.1.2 的精确订阅，配置文件仍只允许上行。
        command = name == "connect_command" and pattern == CONNECT_COMMAND
        if ("{USBMAC}" not in pattern or any(x in topic for x in ("+", "#", "{", "}", "\\", "\x00"))
                or ("DOWNLINK" in topic.upper() and not command) or topic in result):
            raise ValueError(f"非法或重复 topic: {name}")
        if item["enabled"]:
            result[topic] = name
    if not result:
        raise ValueError("至少启用一个监听主题")
    return result


def broadcast_only(config, seconds=None):
    """只调整本次运行新加载的配置，保留广播的验收条件。"""
    if seconds is not None and seconds <= 0:
        raise ValueError("--broadcast-seconds 必须大于零")
    if not config["mqtt"]["topics"]["broadcast"]["enabled"] or not config["broadcast_assertions"]["enabled"]:
        raise ValueError("请先启用 mqtt.topics.broadcast 和 broadcast_assertions")
    for name, item in config["mqtt"]["topics"].items():
        item["enabled"] = name == "broadcast"
    for section in ("connected_data_assertions", "sleep_sync_assertions", "sleep_lifecycle_assertions"):
        config[section]["enabled"] = False
    config["capture"].update(wait_for_operator_trigger=False, startup_wait_seconds=0)
    if seconds is not None:
        config["capture"]["duration_seconds"] = seconds


def sleep_only(config, seconds=None, mac=None, *, history_path=SLEEP_HISTORY):
    """观察连接交互，按历史同步任务验收。datasync 不要求同时启动实时波形。"""
    if seconds is not None and seconds <= 0:
        raise ValueError("--sleep-seconds 必须大于零")
    if mac is not None:
        target = target_mac(mac, config["devices"])
        if not target:
            raise ValueError("--sleep-mac 必须是配置内未排除的床带")
        config["devices"]["include"] = [target]
    if not config["sleep_sync_assertions"]["enabled"]:
        raise ValueError("请先启用 sleep_sync_assertions")
    # 在采集前校验独立配置，已有的本地网关配置无需迁移。
    extra = yaml.safe_load(Path(history_path).read_text(encoding="utf-8"))
    _validate_keys(extra, "config", mapping="sleep_sync_assertions")
    rules = extra["sleep_sync_assertions"]
    _validate_keys(rules, "sleep_sync_assertions", mapping="history_frames")
    _validate_keys(rules["history_frames"], "history_frames", flags="enabled")
    config["sleep_sync_assertions"].update(rules)
    channels = config["mqtt"]["topics"]
    channels["connect_command"] = dict(enabled=True, topic=CONNECT_COMMAND)
    for name, item in channels.items():
        item["enabled"] = name != "broadcast"
    for section in ("broadcast_assertions", "connected_data_assertions", "sleep_lifecycle_assertions"):
        config[section]["enabled"] = False
    window = config["capture"]
    window.update(wait_for_operator_trigger=False, startup_wait_seconds=0)
    window["duration_seconds"] = seconds if seconds is not None else window["sleep_duration_seconds"]


def _expand(value, offline=False):
    if isinstance(value, dict):
        return {k: _expand(v, offline) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v, offline) for v in value]
    if not isinstance(value, str):
        return value

    def env(match):
        key = match[1]
        if key in os.environ:
            return os.environ[key]
        if offline and key in ("MQTT_HOST", "MQTT_USERNAME", "MQTT_PASSWORD"):
            return ""
        raise ValueError(f"缺少环境变量 {key}")

    return re.sub(r"\$\{(\w+)\}", env, value)


def load_config(path=DEFAULT, *, live=False):
    if Path(path) == DEFAULT and not DEFAULT.exists():
        if live:
            raise FileNotFoundError("请复制 bedband.example.yaml 为 bedband.yaml，再填写 MQTT 信息")
        path = EXAMPLE
    with Path(path).open(encoding="utf-8") as stream:
        c = _expand(yaml.safe_load(stream), offline=not live)
    _validate_keys(c, "config", mapping="project gateway devices mqtt capture broadcast_assertions "
                   "connected_data_assertions sleep_sync_assertions sleep_lifecycle_assertions report")
    _validate_keys(c["project"], "project", text="name version")
    _validate_keys(c["gateway"], "gateway", text="usbmac")
    c["gateway"]["usbmac"] = normalize_mac(c["gateway"]["usbmac"])
    devices = c["devices"]
    _validate_keys(devices, "devices", flags="require_all_devices", strings="include exclude")
    for k in ("include", "exclude"):
        devices[k] = list(dict.fromkeys(map(normalize_mac, devices[k])))
    devices["include"] = [m for m in devices["include"] if m not in devices["exclude"]]
    if not devices["include"]:
        raise ValueError("没有目标设备")
    m = c["mqtt"]
    _validate_keys(m, "mqtt", env="host username password", number="port qos keepalive",
                   flags="tls", seconds="connect_timeout_seconds", mapping="reconnect topics")
    if live and not m["host"].strip():
        raise ValueError("mqtt.host 为空")
    if (not 0 < m["port"] <= 65535 or m["qos"] > 2 or m["keepalive"] > 65535
            or not m["connect_timeout_seconds"]):
        raise ValueError("mqtt.port/qos/keepalive/connect_timeout_seconds 无效")
    _validate_keys(m["reconnect"], "reconnect", flags="enabled", number="max_attempts")
    _validate_keys(m["topics"], "topics", mapping=" ".join(CHANNELS))
    topics(c)
    window = c["capture"]
    if isinstance(window, dict):
        window.setdefault("sleep_duration_seconds", window.get("duration_seconds"))
        window.setdefault("sleep_trigger", "miniapp")
    _validate_keys(window, "capture", seconds="duration_seconds startup_wait_seconds sleep_duration_seconds",
                   text="sleep_trigger",
                   optional_seconds="sleep_sync_timeout_seconds", flags="wait_for_operator_trigger")
    if not window["duration_seconds"] or not window["sleep_duration_seconds"]:
        raise ValueError("duration_seconds 和 sleep_duration_seconds 必须大于零")
    if window["sleep_trigger"] not in ("miniapp", "enter"):
        raise ValueError("sleep_trigger 必须为 miniapp 或 enter")
    _validate_rules(c)
    return c
