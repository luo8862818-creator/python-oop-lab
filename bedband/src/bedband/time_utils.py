"""采集文件、终端和报告共用上海时间，原始时间戳仍以 Unix 秒保存。"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    SHANGHAI = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:  # 部分 Windows 环境没有 IANA 时区库
    SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")

RUN_FORMAT = "%Y-%m-%d_%H-%M-%S.%f"


def run_id_for(timestamp):
    return datetime.fromtimestamp(timestamp, SHANGHAI).strftime(RUN_FORMAT)


def run_start(run_id):
    if run_id.endswith("Z"):
        return datetime.strptime(run_id, "%Y%m%dT%H%M%S_%fZ").replace(tzinfo=timezone.utc)
    return datetime.strptime(run_id.removesuffix("_Shanghai"), RUN_FORMAT).replace(tzinfo=SHANGHAI)


def stamp(value, short=False):
    if value is None:
        return "—"
    dt = datetime.fromtimestamp(value, SHANGHAI)
    return dt.strftime("%H:%M:%S.%f" if short else "%Y-%m-%d %H:%M:%S.%f")[:-3]
