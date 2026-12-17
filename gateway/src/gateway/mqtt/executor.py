"""Single-owner Paho event loop. Multiple tasks share one subscription session."""
import json
import logging
import time
from copy import deepcopy

from bedband.mqtt.mqtt_client import make_client
from bedband.protocol.mac_utils import normalize_mac

from ..config_loader import positive
from .matcher import classify, matches, decode
from .task import Task

LOG = logging.getLogger(__name__)


class TransportError(RuntimeError):
    pass


class Executor:
    def __init__(self, settings, *, factory=make_client, clock=time.monotonic, wall=time.time,
                 notify=None):
        self.settings = settings
        self.factory, self.clock, self.wall = factory, clock, wall
        self.client = None
        self.tasks = []
        self.events = []
        self.subscriptions = set()
        self.ready = set()
        self.connected = False
        self.failure = ""
        self._pending = {}
        self._early = {}
        self._next_notice = {}
        self._sub = None
        self.notify = notify or (lambda *args: None)

    def _fail(self, reason):
        LOG.info("MQTT %s", reason)
        self.failure = reason
        self.connected = False
        self.ready.clear()
        for task in self.tasks:
            task.finish("ERROR", reason, self.clock())

    def _connected(self, client, userdata, flags, reason, properties):
        if reason.is_failure:
            self._fail(f"CONNACK 拒绝 {reason}")
        else:
            self.connected = True

    def _subscribed(self, client, userdata, mid, codes, properties):
        if self._sub is None or mid != self._sub[0]:
            return
        if len(codes) != 1 or codes[0].is_failure:
            self._fail("SUBACK 拒绝订阅")
        else:
            self.ready.add(self._sub[1])

    def _published(self, client, userdata, mid, reason, properties):
        task = self._pending.pop(mid, None)
        if task is None:
            # QoS 0 可能在 publish 返回 mid 前同步触发回调。
            self._early[mid] = reason
            return
        self._expire()
        if task.status not in ("WAITING", "UNVERIFIED"):
            return
        task.published_at = self.wall()
        if reason.is_failure:
            task.publish_state = "REJECTED"
            task.finish("ERROR", "MQTT 发布被拒绝", self.clock())
            return
        task.publish_state = "ACKED" if self.settings["qos"] else "SENT"
        self.notify("published", task)
        self._complete(task)

    def _complete(self, task):
        if task.final is not None and task.publish_state in ("ACKED", "SENT"):
            task.finish("RECEIVED", "", self.clock())

    def _message(self, client, userdata, msg):
        self._expire()
        data = decode(msg.payload)
        kind, hits = classify(self.tasks, msg.topic, data, msg.retain)
        event = dict(received_at=self.wall(), arrival=self.clock(), topic=msg.topic, payload=data, kind=kind,
                     size=len(msg.payload), retained=bool(msg.retain), dup=bool(msg.dup),
                     candidates=[t.internal_id for t in hits])
        if msg.topic.startswith("VS/UPLINK/GE/OTA/RSP/") and kind != "MATCHED":
            if kind == "DUPLICATE" and not msg.dup and not hits[0].device_finals:
                # 终报后的进度和再次终报保留原始 taskId，不能重分配给另一条指令。
                if data.get("msgType") == "progress":
                    event["kind"] = "POST_RESULT_PROGRESS"
                elif data.get("msgType") == "result" and any(
                        e["kind"] == "POST_RESULT_PROGRESS" and e["candidates"] == event["candidates"]
                        for e in self.events):
                    event["kind"] = "POST_RESULT_AGAIN"
            self.notify("ota_extra", event)
        self.events.append(event)
        LOG.info("MQTT 收到 %s，长度 %d 字节", kind, len(msg.payload))
        if kind == "AMBIGUOUS":
            for task in hits:
                task.finish("UNVERIFIED", "响应无法唯一归属", self.clock())
        elif kind == "MATCHED":
            task = hits[0]
            terminal = matches(data, task.final_match)
            if msg.topic.startswith("VS/UPLINK/GE/CONNECT/SYNC/DATA/") and matches(data, {"connResult": 0}):
                terminal = True  # 连接失败不会再有 isEnd 尾包
            if task.device_finals:
                if data.get("target") == "" and terminal:
                    # 整条指令被拒绝，没有任何一个设备启动。
                    task.final = data
                else:
                    try:
                        mac = normalize_mac(data.get("mac"))
                    except ValueError:
                        event["kind"] = "INVALID_FIELD"
                        return
                    if mac not in task.device_finals:
                        event["kind"] = "UNMATCHED"
                        return
                    if task.device_finals[mac] is not None:
                        event["kind"] = "DUPLICATE"
                        if terminal and data.get("result") != task.device_finals[mac].get("result"):
                            task.finish("FAIL", f"{mac} 的最终结果相互矛盾", self.clock())
                        return
                    event["device"] = mac
                    if terminal:
                        task.device_finals[mac] = data
                        if all(task.device_finals.values()):
                            task.final = dict(task.device_finals)
            elif terminal:
                task.final = data
            task.responses.append(event)
            if task.final is not None:
                self._complete(task)
            self.notify("response", task, data)

    def _expire(self):
        now = self.clock()
        for task in self.tasks:
            if task.status != "WAITING":
                continue
            if task.publish_state == "PENDING" and now >= task.ack_deadline:
                task.publish_state = "TIMEOUT"
                task.finish("ERROR", "MQTT 发布确认超时", now)
            elif task.final is None and now >= task.deadline:
                task.finish("TIMEOUT", "业务响应超时", now)
            elif now >= self._next_notice.get(task.internal_id, task.start + 15):
                self._next_notice[task.internal_id] = now + 15
                self.notify("waiting", task, now)

    def _pump(self, until, deadline=None, stage=""):
        while not until() and not self.failure:
            self._expire()
            if until():
                break
            limits = [self.clock() + 0.1]
            if deadline is not None:
                if self.clock() >= deadline:
                    self._fail(f"{stage} 超时")
                    break
                limits.append(deadline)
            for t in self.tasks:
                if t.status == "WAITING":
                    if t.final is None:
                        limits.append(t.deadline)
                    if t.publish_state == "PENDING":
                        limits.append(t.ack_deadline)
            self.poll(max(0, min(limits) - self.clock()))
        if self.failure:
            raise TransportError(self.failure)

    def poll(self, timeout=0.0):
        self._expire()
        try:
            rc = self.client.loop(timeout=timeout)
            if rc and not self.failure:
                self._fail(f"MQTT 网络中断 rc={rc}")
        except OSError as exc:
            self._fail(f"MQTT 网络异常 {type(exc).__name__}")

    def connect(self):
        if self.client is not None:
            self.close()
        self.failure = ""
        self._pending.clear()
        self._early.clear()
        self._sub = None
        m = self.settings
        deadline = self.clock() + m["connect_timeout_seconds"]
        try:
            c = self.client = self.factory(m)
            c.on_connect, c.on_subscribe = self._connected, self._subscribed
            c.on_message, c.on_publish = self._message, self._published
            c.on_disconnect = lambda *_: self._fail("MQTT 连接断开")
            if c.connect(m["host"], m["port"], m["keepalive"]):
                self._fail("MQTT 连接提交失败")
            self._pump(lambda: self.connected, deadline, "CONNACK")
            self.notify("connected")
            for topic in sorted(self.subscriptions):
                self.subscribe(topic)
        except OSError as exc:
            self._fail(f"MQTT 连接异常 {type(exc).__name__}")
            raise TransportError(self.failure) from exc

    def subscribe(self, topic):
        if not self.connected:
            raise TransportError("MQTT 尚未连接")
        if topic in self.ready:
            return
        try:
            rc, mid = self.client.subscribe(topic, self.settings["qos"])
        except OSError as exc:
            self._fail("订阅网络异常")
            raise TransportError(self.failure) from exc
        if rc:
            raise TransportError("订阅提交失败")
        self._sub = mid, topic
        deadline = self.clock() + self.settings["subscribe_timeout_seconds"]
        self._pump(lambda: topic in self.ready, deadline, "SUBACK")
        self._sub = None
        self.subscriptions.add(topic)
        self.notify("subscribed", topic)
        LOG.info("已确认订阅 %s", topic)

    def publish(self, topic, payload, *, response_topic, match, timeout, final_match=None,
                response_macs=()):
        if response_topic not in self.ready:
            raise TransportError("响应主题尚未确认订阅")
        if not isinstance(payload, (bytes, str, dict)):
            raise TypeError("payload 必须为 dict、str 或 bytes")
        wire = json.dumps(payload, ensure_ascii=False, allow_nan=False) if isinstance(payload, dict) else payload
        start = self.clock()
        task = Task(topic, deepcopy(payload), response_topic, dict(match), dict(final_match or {}),
                    self.wall(), start, start + positive(timeout, "timeout"),
                    start + self.settings["publish_timeout_seconds"])
        task.device_finals = dict.fromkeys(response_macs)
        self.tasks.append(task)
        LOG.info("MQTT 任务 %s 下发 %s", task.internal_id, topic)
        try:
            info = self.client.publish(topic, wire, qos=self.settings["qos"], retain=False)
        except OSError:
            task.publish_state = "FAILED"
            self._fail("MQTT 发布网络异常")
            return task
        task.mid = info.mid
        if info.rc:
            task.publish_state = "FAILED"
            task.finish("ERROR", f"发布提交失败 rc={info.rc}", self.clock())
        else:
            task.submitted = True
            self.notify("submitted", task)
            self._pending[info.mid] = task
            if info.mid in self._early:
                self._published(self.client, None, info.mid, self._early.pop(info.mid), None)
        return task

    def wait_response(self, task):
        if not any(item is task for item in self.tasks):
            raise ValueError("任务不属于当前执行器")
        if task.status == "WAITING":
            try:
                self._pump(lambda: task.status != "WAITING")
            except TransportError:
                if task.status == "WAITING":
                    raise
        return task.final if task.status == "RECEIVED" else None

    def close(self):
        if self.client is not None:
            self.client.on_disconnect = None
            try:
                self.client.disconnect()
            except OSError:
                pass
            self.client = None
        self._fail("会话关闭")
