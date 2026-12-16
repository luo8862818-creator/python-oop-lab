import re


class LengthError(ValueError):
    pass


def decode_hex(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9A-Fa-f]{2})+", value):
        raise ValueError("需要非空、偶数长度的十六进制字符串")
    return bytes.fromhex(value)


def signed(byte):
    return byte - 256 if byte >= 128 else byte


def annotate(d, *, broadcast):
    d["presence_name"] = {0: "未知", 1: "无人", 2: "安静在位", 3: "体动",
                          4: "重物", 15: "休眠通知"}.get(d["presence"], "保留")
    d["stage_name"] = {0: "无效", 1: "清醒", 2: "快速眼动", 3: "浅睡",
                       4: "深睡", 255: "无效"}.get(d["sleep_stage"], "保留")
    ranges = {"quality": (0, 100), "hr": (50, 200), "resp": (0, 100),
              "hrv_sdnn": (3, 120), "hrv_quality": (0, 100), "battery": (0, 100),
              "systolic": (80, 180) if broadcast else (1, 254),
              "diastolic": (50, 100) if broadcast else (1, 254),
              "activity": (0, 10), "temperature": (-40, 80), "piezo": (0, 3),
              "resistive": (0, 1), "hr_gain": (1, 8), "resp_gain": (1, 8),
              "placement": (0, 3), "resp_status": (0, 2)}
    validity = {}
    for key, (low, high) in ranges.items():
        if key not in d:
            continue
        value = d[key]
        status = "正常" if low <= value <= high else "无效"
        if key in ("systolic", "diastolic") and broadcast and value == 254:
            status = "无血压功能"
        if key == "temperature" and value == 100:
            status = "传感器异常"
        if broadcast and key.startswith("hrv_") and d["presence"] in (0, 1):
            status = "无效"
        validity[key] = status
    d["validity"] = validity
    return d
