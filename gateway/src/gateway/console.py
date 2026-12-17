"""只显示任务标识、阶段和结果，不输出配置或凭据。"""
import os
import re
from datetime import datetime

from bedband.time_utils import SHANGHAI


def emit(text):
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        import sys
        safe = text.translate(str.maketrans({"✓": "[OK]", "█": "#", "░": "-"}))
        encoding = sys.stdout.encoding or "ascii"
        print(safe.encode(encoding, "replace").decode(encoding), flush=True)


def compact():
    return os.environ.get("GATEWAY_COMPACT") == "1"


def detail(text):
    if not compact():
        emit(text)


class Console:
    def __init__(self):
        self.last = {}
        self.pair_wait = {}

    @staticmethod
    def line(text, when=None):
        dt = datetime.now(SHANGHAI) if when is None else datetime.fromtimestamp(when, SHANGHAI)
        emit(f"[{dt.strftime('%H:%M:%S:%f')[:-3]}] {text}")

    def ota_packet(self, packet):
        from .report.report_generator import ota_summary
        self.line(ota_summary(packet), packet["received_at"])

    def case(self, case_id, name, device, timeout):
        if compact():
            return
        emit("-" * 55)
        emit(f"用例编号：{case_id}\n用例名称：{name}\n目标设备：{device}\n最大等待：{timeout} 秒")

    def __call__(self, event, *args):
        if event == "pair_wait":
            first, second, quiet = args
            for t in (first, second):
                self.pair_wait[t.internal_id] = quiet
            return
        if event == "ota_extra":
            self.ota_packet(args[0])
            return
        if event == "waiting":
            task, now = args
            if "/CONNECT/" in task.topic:
                self.line(f"{task.payload['data']['action']} 等待响应 {int(now-task.start)} 秒，"
                          f"剩余约 {max(0, round(task.deadline-now))} 秒")
            if "/OTA/" in task.topic:
                from .protocol.ota import wait_stage
                label = task.payload.get("taskId") or "无 taskId"
                if task.internal_id in self.pair_wait:
                    self.line(f"本地观察 · {str(label)[:8]} 尚缺独立终报，另一任务已返回。"
                              f"两条任务连续 {self.pair_wait[task.internal_id]:g} 秒无新进度将停止等待。")
                    return
                self.line(f"本地等待 · {str(label)[:8]} 上次状态：{wait_stage(task)} · "
                          f"已等 {int(now-task.start)} 秒，总时限剩余约 {max(0, round(task.deadline-now))} 秒")
            return
        if event == "submitted" and "/OTA/" in args[0].topic:
            task = args[0]
            self.line(f"发送 OTA · taskId={task.payload.get('taskId', '缺失')} · 单条最多等待 "
                      f"{task.deadline-task.start:g} 秒，下载 100% 后仍需最终 result", task.started_at)
        if event == "response" and "/OTA/" in args[0].topic:
            self.ota_packet(args[0].responses[-1])
            return
        if compact() and event != "lost":
            if event in ("submitted", "response"):
                from .report.report_generator import describe, redact
                task = args[0]
                received = event == "response"
                payload = redact(args[1] if received else task.payload)
                topic = task.response_topic if received else task.topic
                text = describe(payload, topic, received)
                if received and isinstance(payload, dict) and payload.get("model"):
                    text += f" · 型号 {payload['model']}"
                self.line(("收到  " if received else "发送  ") + text)
            elif event == "connecting":
                self.line("正在连接网关…")
            return
        if event == "connecting":
            emit("================ USB 蓝牙网关自动化测试 ================")
            self.line("MQTT 正在连接")
        elif event == "connected":
            self.line("MQTT 连接成功")
        elif event == "subscribed":
            topic = args[0]
            label = next((k for k in ("OTA", "CONFIG", "CONNECT") if f"/{k}/" in topic), "")
            self.line(f"{label} 响应主题订阅成功 {topic}")
        elif event == "lost":
            self.line(f"{args[0]}，等待重连，不重发指令")
        elif event == "submitted":
            task = args[0]
            emit(f"内部任务编号：{task.internal_id}")
            if isinstance(task.payload, dict) and "taskId" in task.payload:
                emit(f"taskId：{task.payload['taskId']}")
            if "/OTA/" in task.topic and isinstance(task.payload, dict):
                for device in task.payload.get("device") or []:
                    if isinstance(device, dict):
                        emit(f"升级目标：{task.payload.get('target')} · {device.get('mac')}")
            command = "OTA " if "/OTA/" in task.topic else ""
            self.line(f"{command}指令已提交")
        elif event == "published":
            self.line("MQTT 发布确认成功" if args[0].publish_state == "ACKED" else "QoS 0 已发送")
            if args[0].final is None:
                self.line("等待网关业务响应")
        elif event == "response":
            task, data = args
            terminal = task.final is data or (task.device_finals and data.get("msgType") == "result")
            for key, title in (("downloadPercent", "固件下载"), ("transferPercent", "固件传输")):
                value = data.get(key)
                if not isinstance(value, str) or not re.fullmatch(r"(?:100|[1-9]?0)%", value):
                    continue
                marker = (task.internal_id, data.get("mac"), key)
                if self.last.get(marker) == value:
                    continue
                self.last[marker] = value
                n = int(value[:-1]) // 10
                label = f"{data['mac']} " if "mac" in data else ""
                self.line(f"{label}{title} {value:>4}  {'█' * n}{'░' * (10 - n)}")
                if n == 10 and not terminal:
                    self.line("下载完成，等待后续响应" if key == "downloadPercent" else "传输完成，等待最终升级结果")
            if terminal:
                self.line(f"收到最终响应 {data.get('mac', '')}")
                for field in ("msgType", "result"):
                    if field in data:
                        self.line(f"{field} = {data[field]!r}")

    @staticmethod
    def finish(result, elapsed):
        if result["status"] == "PASS":
            for field in ("taskId", "usbmac", "action", "result"):
                emit(f"✓ {field} 校验通过")
        elif result.get("reason"):
            emit(result["reason"])
        emit(f"测试结果：{result['status']}\n测试耗时：{elapsed:.2f} 秒")
