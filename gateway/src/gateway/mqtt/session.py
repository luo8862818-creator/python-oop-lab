"""跨用例 MQTT 会话。网络循环、发布和订阅均在同一把锁下调用 Paho。"""
from threading import Condition, Event, Thread
from time import monotonic
from types import SimpleNamespace

from ..config_loader import positive
from .executor import Executor, TransportError
from .matcher import matches


class MqttSession:
    def __init__(self, settings, *, retry_delay=1, **options):
        self.engine = Executor(settings, **options)
        self.retry_delay = positive(retry_delay, "retry_delay")
        self._changed = Condition()
        self._stop = Event()
        self._thread = None
        self._online = False
        self._error = ""
        self._losses = 0

    def connect(self):
        with self._changed:
            if self._stop.is_set():
                raise TransportError(self._error or "会话已关闭")
            if self._thread is None:
                self.engine.notify("connecting")
                try:
                    self.engine.connect()
                except (Exception, KeyboardInterrupt):
                    self.engine.close()
                    raise
                self._online = True
                self._thread = Thread(target=self._listen, name="gateway-mqtt", daemon=True)
                self._thread.start()
            elif not self.wait_ready(self.engine.settings["connect_timeout_seconds"]):
                raise TransportError("等待 MQTT 恢复连接超时")

    def _listen(self):
        delay = self.retry_delay
        try:
            while not self._stop.is_set():
                with self._changed:
                    if self._stop.is_set():
                        break
                    if self._online:
                        if not self.engine.failure:
                            self.engine.poll()
                        if self.engine.failure:
                            self._losses += 1
                            self._online = False
                            self.engine.notify("lost", self.engine.failure)
                    else:
                        try:
                            # Executor.connect 丢弃旧客户端，只恢复此前确认的订阅。
                            self.engine.connect()
                        except TransportError as exc:
                            self.engine.notify("lost", str(exc))
                            delay = min(30, delay * 2)
                        else:
                            self._online = True
                            delay = self.retry_delay
                    self._changed.notify_all()
                # 不持锁休眠，让用例可以提交新任务或读取已到达的响应。
                self._stop.wait(0.01 if self._online else delay)
        except Exception as exc:
            self._error = f"监听异常 {type(exc).__name__}"
            self._stop.set()
        finally:
            with self._changed:
                self._online = False
                if self._error:
                    self.engine._fail(self._error)
                self.engine.close()
                self._changed.notify_all()

    def wait_ready(self, timeout):
        with self._changed:
            self._changed.wait_for(lambda: (self._online and not self.engine.failure)
                                   or self._stop.is_set(), timeout)
            return self._online and not self.engine.failure and not self._stop.is_set()

    def _require_online(self):
        if not self._online or self._stop.is_set() or self.engine.failure:
            raise TransportError(self._error or "MQTT 未就绪，指令未发送")

    def subscribe(self, topic):
        with self._changed:
            self._require_online()
            self.engine.subscribe(topic)

    def publish(self, *args, **kwargs):
        with self._changed:
            self._require_online()
            task = self.engine.publish(*args, **kwargs)
            self._changed.notify_all()
            return task

    def _check_task(self, task):
        if not any(item is task for item in self.engine.tasks):
            raise ValueError("任务不属于当前会话")

    def wait_response(self, task):
        with self._changed:
            self._check_task(task)
            self._changed.wait_for(lambda: task.status != "WAITING")
            return task.final if task.status == "RECEIVED" else None

    def wait_progress(self, task, field, value, timeout, *, where=None):
        """匹配已到达或未来的中间报文，局部超时不结束整个任务。"""
        end = monotonic() + positive(timeout, "timeout")
        expected = dict(where or {})
        expected[field] = value
        with self._changed:
            self._check_task(task)
            index = 0
            while True:
                while index < len(task.responses):
                    data = task.responses[index]["payload"]
                    index += 1
                    if data is not task.final and data.get("msgType") != "result" and matches(data, expected):
                        return data
                remaining = end - monotonic()
                if task.status != "WAITING" or task.final is not None or remaining <= 0:
                    return None
                self._changed.wait(remaining)

    def collect(self, task, seconds):
        """只收集窗口内新到的消息，包括迟到、重复和归属不明的候选报文。"""
        end = monotonic() + positive(seconds, "seconds")
        with self._changed:
            self._check_task(task)
            start = len(self.engine.events)
            self._changed.wait_for(self._stop.is_set, max(0, end - monotonic()))
            return [e for e in self.engine.events[start:] if task.internal_id in e["candidates"]]

    def mark(self):
        with self._changed:
            return len(self.engine.tasks), len(self.engine.events)

    def observe(self, topic, settle, seconds):
        """被动上报没有 taskId；只取连续在线、订阅已确认的单调时间窗口。"""
        with self._changed:
            self._require_online()
            if topic not in self.engine.ready:
                raise TransportError("观测主题尚未确认订阅")
            losses = self._losses
            first = len(self.engine.events)
            start = monotonic() + settle
            end = start + seconds
            interrupted = self._changed.wait_for(
                lambda: self._losses != losses or self._stop.is_set(), settle + seconds)
            if interrupted:
                raise TransportError("观测期间 MQTT 连接中断")
            self._require_online()
            return [e for e in self.engine.events[first:] if e["topic"] == topic
                    and start <= e["arrival"] < end]

    def wait_candidate(self, mark, task, timeout):
        """重复指令无法唯一归属时，仍收集候选最终报文，绝不据此通过。"""
        def received():
            return any(task.internal_id in e["candidates"] and e["payload"].get("msgType") == "result"
                       for e in self.engine.events[mark[1]:])

        with self._changed:
            self._changed.wait_for(lambda: (received() and task.publish_state != "PENDING")
                                   or not self._online or self._stop.is_set()
                                   or task.status in ("TIMEOUT", "ERROR"), timeout)
            return received()

    def records(self, mark):
        with self._changed:
            tasks, events = mark
            return SimpleNamespace(settings=self.engine.settings, tasks=self.engine.tasks[tasks:],
                                   events=self.engine.events[events:])

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
