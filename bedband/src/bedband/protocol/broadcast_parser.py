"""BCG V1.0.5 §2.1.1。adv 和 scan 各自构成独立 AD 序列。"""
from .common import LengthError, annotate, decode_hex, signed


def ad_structures(raw):
    pos = 0
    while pos < len(raw):
        size = raw[pos]
        end = pos + size + 1
        if not size:
            if any(raw[pos:]):
                raise LengthError("AD 结束符之后存在非零数据")
            break
        if end > len(raw):
            raise LengthError(f"AD 长度越界 offset={pos}, length={size}")
        yield raw[pos + 1], raw[pos + 2:end]
        pos = end


def parse_broadcast(adv, scan=""):
    matches = []
    for source, value in (("adv", adv), ("scan", scan)):
        if value == "":
            continue
        for kind, data in ad_structures(decode_hex(value)):
            if kind == 0xFF and data.startswith(b"VS\x01\x03"):
                matches.append((source, data[3:]))
    if not matches:
        raise ValueError("未找到 0xFF / 0x5653 / 协议 01 / Data Type 03")
    source, data = matches[0]
    if any(other != data for _, other in matches):
        raise ValueError("多个 BCG 厂商段内容冲突")
    if len(data) != 17:
        raise LengthError(f"BCG Data 应为 17 字节，实际 {len(data)}")
    status = data[7]
    mode = status & 3
    result = dict(source=source, firmware=data[1], mac_suffix=data[2:6].hex().upper(),
                  timezone_code=signed(data[6]), timezone_minutes=signed(data[6]) * 15,
                  status=status, work_mode=mode, time_synced=bool(status & 4),
                  sleep_stage=status >> 4, battery=data[8], product=data[9] >> 4,
                  presence_byte=f"0x{data[9]:02X}", presence=data[9] & 15,
                  quality=data[10], hr=data[11], resp=data[12],
                  hrv_sdnn=data[13], systolic=data[14], diastolic=data[15], raw16=data[16])
    if mode == 1:
        result["voltage_mv"] = data[16] * 10 + 2000
    elif mode in (2, 3):
        result["hrv_quality"] = data[16]
    return annotate(result, broadcast=True)
