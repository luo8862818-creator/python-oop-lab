import json

from utils.variable import find_value


def reject_constant(value):
    raise ValueError("非法 JSON 数值")


def decode(raw):
    try:
        data = json.loads(raw.decode("utf8"), parse_constant=reject_constant)
        # 孤立的 Unicode 代理码不能写入 UTF-8 报告，溢出浮点数也不是有效 JSON。
        json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf8")
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def matches(data, expected):
    for path, value in expected.items():
        found, actual = find_value(data, path)
        if not found or type(actual) is not type(value) or actual != value:
            return False
    return True


def classify(tasks, topic, data, retained):
    if retained:
        return "RETAINED", []
    if data is None:
        return "MALFORMED", []
    candidates = [t for t in tasks if t.response_topic == topic]
    hits = [t for t in candidates if matches(data, t.match)]
    # 缺少 taskId 的负向测试结束后，不让弱关联抢占后续有明确 ID 的恢复响应。
    if any("taskId" in t.match for t in hits):
        hits = [t for t in hits if "taskId" in t.match or t.status == "WAITING"]
    if not hits:
        for task in candidates:
            for path, expected in task.match.items():
                found, value = find_value(data, path)
                if not found or type(value) is not type(expected):
                    return "INVALID_FIELD", []
        return "UNMATCHED", []
    # 同一会话的旧请求也可能迟到，不能凭到达顺序把消息分给新请求。
    if len(hits) > 1:
        return "AMBIGUOUS", hits
    task = hits[0]
    if task.final is not None:
        return "DUPLICATE", hits
    if task.status != "WAITING":
        return "LATE", hits
    return "MATCHED", hits
