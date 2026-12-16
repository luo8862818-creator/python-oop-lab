"""按同一设备、同一任务的到达顺序校验历史帧。"""

from collections import Counter

from ..protocol.history_frames import parse_history_frame


def validate_history(rows):
    numbers, errors = [], []
    started = False
    expected = None
    for row in rows:
        packet = row["item"]
        data = packet.get("syncData")
        if not isinstance(data, list):
            continue  # 数组类型由 packet_errors 校验
        for index, value in enumerate(data):
            try:
                kind, number = parse_history_frame(value)
            except ValueError as exc:
                errors.append(f"pkgSeq={packet.get('pkgSeq')} syncData[{index}] {exc}")
                continue
            if kind == "start":
                if started or numbers or expected is not None:
                    errors.append("开始标志重复或位置错误")
                started = True
            elif kind == "end":
                if expected is not None:
                    errors.append("结束标志重复")
                expected = number
            else:
                if expected is not None:
                    errors.append("结束标志后仍有数据")
                numbers.append(number)

    if not started:
        errors.append("缺少开始标志")
    if expected is None:
        errors.append("缺少结束标志")
    counts = Counter(numbers)
    # 结束帧也能揭示最后一条缺失。序号和声明数量均为两字节。
    limit = max(expected or 0, max(counts, default=-1) + 1)
    missing = [f"{n:04X}" for n in range(limit) if n not in counts]
    duplicates = [f"{n:04X}" for n, count in counts.items() if count > 1]
    if missing:
        errors.append("缺失 " + "、".join(missing))
    if duplicates:
        errors.append("重复 " + "、".join(duplicates))
    if any(a > b for a, b in zip(numbers, numbers[1:])):
        errors.append("有效帧乱序")
    if expected is not None and expected != len(numbers):
        errors.append(f"期望 {expected} 条，实际 {len(numbers)} 条")
    return dict(status="FAIL" if errors else "PASS", expected=expected, actual=len(numbers),
                missing=missing, duplicates=duplicates, errors=errors)
