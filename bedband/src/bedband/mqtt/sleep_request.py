"""网关 V1.6 §3.1.2 示例 5，SM02 历史睡眠同步。"""
import json
import sys
import time
from datetime import datetime
from uuid import uuid4

from ..config_loader import CONNECT_COMMAND
from ..time_utils import SHANGHAI


def enter_pressed():
    """非阻塞检查回车，保持 MQTT 事件循环运转。"""
    if sys.platform == "win32":
        import msvcrt

        while msvcrt.kbhit():
            key = msvcrt.getwch()
            if key in ("\x00", "\xe0"):
                msvcrt.getwch()
            elif key == "\r":
                return True
        return False

    from select import select

    return bool(select([sys.stdin], [], [], 0)[0]) and sys.stdin.readline() == "\n"


def publish_sleep_requests(client, collector, *, progress=False):
    """一个时间区间，每台一个 UUID。只在首次回车时提交，不因重连重发。"""
    if collector.sleep_trigger != "enter" or collector.subscribed_at is None or collector.requests:
        return
    usb = collector.config["gateway"]["usbmac"]
    topic = CONNECT_COMMAND.replace("{USBMAC}", usb)
    if collector.channels.get(topic) != "connect_command":
        raise ValueError("本轮未订阅目标网关连接指令")
    start = int(collector.subscribed_at * 1000)
    end = int(time.time() * 1000)
    if end <= start:
        if progress:
            print("请求区间无效，请检查本机时间，稍后再按回车。", flush=True)
        return
    if progress:
        times = [datetime.fromtimestamp(value / 1000, SHANGHAI).isoformat(" ", timespec="milliseconds")
                 for value in (start, end)]
        print(f"本轮历史请求范围 {times[0]} → {times[1]}", flush=True)
    for mac in collector.devices:
        task_id = str(uuid4())
        data = dict(usbmac=usb, action="datasync", mac=mac.lower(), dev_type=2, uuid_type=2,
                    service_uuid="b75c49d204a34071a0b5358501008307",
                    write_uuid="b75c49d204a34071a0b5358502008307",
                    notify_uuid="b75c49d204a34071a0b5358503008307",
                    now_tz=32, now_timestamp=end, start_timestamp=start, end_timestamp=end)
        payload = json.dumps(dict(type="cmd", taskId=task_id, data=data))
        request = dict(taskId=task_id, start_ms=start, end_ms=end, submitted=False)
        collector.requests[mac] = request
        try:
            info = client.publish(topic, payload, qos=0, retain=False)
            if info.rc:
                raise RuntimeError(f"MQTT rc={info.rc}")
        except (OSError, RuntimeError, ValueError) as exc:
            request["error"] = f"提交失败 {exc}"
        else:
            request["submitted"] = True
        if progress:
            print(f"脚本下发 {mac} datasync taskId={task_id} "
                  f"{request.get('error', '已提交，等待网关回包')}", flush=True)
