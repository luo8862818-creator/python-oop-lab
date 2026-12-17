"""识别协议样本及 SM02 实机上报的 E3 历史帧。

1166200000 开始，116B40 / 116830 后的两字节从 0000 递增至 0016，
116C50 后的 0017 对应 23 条数据。实机也有 116B41 / 116C51。载荷保持不透明。
"""

from .connected_data_parser import parse_connected


def parse_history_frame(value):
    frames = parse_connected(value)
    if len(frames) != 1 or frames[0]["type"] != 0xE3:
        raise ValueError("需要单个 E3 文件操作响应")
    body = frames[0]["response_hex"]
    if body == "1166200000":
        return "start", None
    if len(body) >= 10:
        number = int(body[6:10], 16)
        if body[:6] in ("116b40", "116b41", "116830"):
            return "data", number
        if body[:6] in ("116c50", "116c51") and len(body) == 10:
            return "end", number
    raise ValueError("未识别或不完整的历史帧")
