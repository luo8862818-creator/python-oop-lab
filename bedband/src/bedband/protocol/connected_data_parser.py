"""BCG V1.0.5 §3.5.1。按 TYPE/LENGTH/VALUE 边界遍历。"""
from struct import iter_unpack

from .common import LengthError, annotate, decode_hex, signed

TYPES = ("设备信息", "心率波形", "加速度", "电量", "呼吸波形", "体动", "算法结果")
RESPONSES = {0xE0: "设置参数响应", 0xE1: "获取参数响应", 0xE2: "工作响应", 0xE3: "文件操作响应"}
RESULT_FIELDS = ("presence quality hr resp hrv_sdnn hrv_quality activity_seq activity "
                 "hr_fluctuation resp_fluctuation sleep_stage piezo resistive hr_gain "
                 "resp_gain temperature diastolic systolic placement resp_status").split()


def _algorithm(v, order):
    # §3.5.1.7 逐项说明为 20 字节 + 8 字节 AHI。未定义的扩展原样保留。
    offset = len(RESULT_FIELDS)
    if len(v) < offset + 8:
        raise LengthError(f"TYPE=06 算法或 AHI 字段不完整，实际 {len(v)} 字节")
    d = dict(zip(RESULT_FIELDS, v))
    d["temperature"] = signed(d["temperature"])
    a = v[offset:]
    ahi = dict(duration_raw=a[:2].hex(), parameter_raw=a[2:4].hex(),
               event_type=a[4], flag=a[5], confidence=a[6], parameter_type=a[7],
               byte_order=order or "待确认")
    if order:
        ahi["duration_s"] = int.from_bytes(a[:2], order)
        ahi["parameter_value"] = int.from_bytes(a[2:4], order)
    if len(a) > 8:
        ahi["extension_hex"] = a[8:].hex()
    d["ahi"] = ahi
    return annotate(d, broadcast=False)


def _value(kind, v, order):
    if kind in RESPONSES:
        if kind == 0xE2 and v[:1] == b"\x01":
            return dict(response_code=v[0], device_info=_value(0, v[1:], order))
        return dict(response_hex=v.hex())
    if kind == 6:
        return _algorithm(v, order)
    if kind in (1, 4, 5):
        if len(v) < 3 or (len(v) - 1) % 2:
            raise LengthError("波形缺序号或数据点残缺")
        return dict(seq=v[0], samples=[x for x, in iter_unpack(">H", v[1:])])
    if kind == 2:
        # 正文列出序号及温度各一字节，点数公式却仅扣除一字节。
        if len(v) < 8 or (len(v) - 2) % 6:
            raise LengthError("加速度序号、温度或三轴数据不完整，协议点数公式待确认")
        return dict(seq=v[0], temperature=signed(v[1]), xyz=list(iter_unpack(">hhh", v[2:])))
    if kind == 3:
        if len(v) != 3:
            raise LengthError("电量字段长度应为 3")
        return dict(battery=v[0], voltage_mv=int.from_bytes(v[1:], "big"))
    if kind == 0:
        if len(v) < 5:
            raise LengthError("设备信息不完整")
        return dict(protocol=v[0], battery=v[1], voltage_mv=int.from_bytes(v[2:4], "big"),
                    flags=v[4], params_hex=v[5:].hex())
    return dict(unknown=True, value_hex=v.hex())


def parse_connected(data, ahi_byte_order=None):
    raw = decode_hex(data)
    pos = 0
    frames = []
    while pos < len(raw):
        if pos + 2 > len(raw):
            raise LengthError(f"包头不完整 offset={pos}")
        kind, size = raw[pos:pos + 2]
        end = pos + 2 + size
        if end > len(raw):
            raise LengthError(f"TYPE={kind:02X} 声明长度 {size}，剩余 {len(raw) - pos - 2}")
        name = TYPES[kind] if kind < len(TYPES) else RESPONSES.get(kind, "未知")
        frames.append(dict(type=kind, name=name, length=size, offset=pos,
                           **_value(kind, raw[pos + 2:end], ahi_byte_order)))
        pos = end
    return frames
