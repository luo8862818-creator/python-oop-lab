from uuid import UUID

from .common import decode_hex


def packet_errors(p, rules):
    """校验 MQTT 单包。跨包的历史帧序号和声明数量在任务层检查。"""
    errors = []
    task = p.get("taskId")
    if not isinstance(task, str) or not task.strip():
        if rules["task"]["require_task_id"]:
            errors.append("taskId 缺失或格式错误")
    elif rules["task"]["require_uuid4"]:
        try:
            uid = UUID(task)
            if uid.version != 4 or str(uid) != task.lower():
                raise ValueError
        except ValueError:
            errors.append("taskId 非 UUIDv4")
    conn = p.get("connResult")
    if type(conn) is not int or conn == 0 or conn != rules["expected_conn_result"]:
        return errors + [f"连接失败或 connResult 非法 ({conn!r})"]
    if type(p.get("pkgSeq")) is not int:
        errors.append("pkgSeq 必须为整数")
    if type(p.get("isEnd")) is not bool:
        errors.append("isEnd 必须为布尔值")
    if p.get("dataType") != rules["expected_data_type"]:
        errors.append("dataType 错误")
    sr = rules["sync_result"]
    result = p.get("syncResult")
    if result in sr["failure_values"]:
        errors.append(f"syncResult 同步异常 {result}")
    elif result != (sr["completed"] if p.get("isEnd") is True else sr["normal"]):
        if p.get("isEnd") is not True or sr["require_complete"] or result != sr["normal"]:
            errors.append(f"syncResult 与阶段不符 {result!r}")
    data = p.get("syncData")
    if not isinstance(data, list):
        return errors + ["syncData 必须是数组"]
    cfg = rules["sync_data"]
    if cfg["check_count_matches_array"] and (
            type(p.get("syncDataCnt")) is not int or p["syncDataCnt"] != len(data)):
        errors.append(f"syncDataCnt 数量不一致，实际 {len(data)}")
    if not data and not cfg["allow_empty_packet"]:
        errors.append("syncData 为空")
    if cfg["validate_hex"]:
        for i, value in enumerate(data):
            try:
                decode_hex(value)
            except ValueError:
                errors.append(f"syncData[{i}] 非法十六进制")
    return errors
