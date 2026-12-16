"""单线程接收，先保存原文，再按设备拆分。时间统一为 Unix 秒。"""
import base64
from collections import defaultdict
import json
from pathlib import Path
import time

from ..config_loader import ROOT, topics
from ..protocol.broadcast_parser import parse_broadcast
from ..protocol.common import LengthError
from ..protocol.connected_data_parser import parse_connected
from ..protocol.mac_utils import normalize_mac, target_mac
from ..protocol.sync_data_parser import packet_errors
from ..time_utils import run_id_for


class Collector:
    def __init__(self, config, directory=None):
        self.config = config
        self.channels = topics(config)
        self.channel_messages = dict.fromkeys(self.channels.values(), 0)
        self.sleep_trigger = config["capture"]["sleep_trigger"] if "connect_command" in self.channel_messages else None
        self.requests = {}
        self.devices = {mac: defaultdict(list) for mac in config["devices"]["include"]}
        self.errors = []
        self.interruptions = []
        self.directory = Path(directory) if directory else ROOT / "logs"
        self.started_at = time.time()
        self.subscribed_at = None
        self.ended_at = None
        self.stop_reason = None
        self.run_id = run_id_for(self.started_at)
        self.outside = {}
        self.messages = 0

    def _save(self, group, row):
        self.directory.mkdir(exist_ok=True, parents=True)
        path = self.directory / f"{group}_{self.run_id}.jsonl"
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=True) + "\n")

    def error(self, reason, **meta):
        row = dict(meta, reason=reason)
        self.errors.append(row)
        if self.config["report"]["save_failure_details"]:
            self._save("error", row)

    def receive(self, topic, payload, at=None, *, retained=False):
        self.messages += 1
        meta = dict(received_at=time.time() if at is None else at, topic=topic,
                    message_id=self.messages, retained=retained)
        if isinstance(payload, str):
            payload = payload.encode()
        channel = self.channels.get(topic)
        if channel:
            self.channel_messages[channel] += 1  # 在解析、保留消息和设备筛选之前统计
        if self.config["report"]["save_raw_mqtt"] and channel != "connect_command":
            try:
                raw = dict(payload=payload.decode("utf8"))
            except UnicodeDecodeError:
                raw = dict(payload_base64=base64.b64encode(payload).decode())
            self._save("mqtt_raw", {**meta, **raw})
        if not channel or retained:  # 历史保留消息不能证明本次实际收到实时数据
            return []
        try:
            obj = json.loads(payload)
            if not isinstance(obj, dict):
                raise ValueError("MQTT payload 非对象")
            if channel == "connect_command":
                data = obj.get("data")
                if obj.get("type") != "cmd" or not isinstance(data, dict):
                    raise ValueError("连接指令缺少 type=cmd 或 data 对象")
                # 只保存目标设备关联所需字段，不落盘整条下行指令。
                obj = dict(taskId=obj.get("taskId"), usbmac=data.get("usbmac"),
                           mac=data.get("mac"), action=data.get("action"))
                if obj["action"] == "datasync":
                    for key in ("start_timestamp", "end_timestamp"):
                        if type(data.get(key)) is int:
                            obj[key] = data[key]
            if normalize_mac(obj.get("usbmac")) != self.config["gateway"]["usbmac"]:
                raise ValueError("usbmac 与网关配置不符")
            items = obj.get("device") if channel in ("broadcast", "connected_data") else [obj]
            if not isinstance(items, list):
                raise ValueError("device 非数组")
        except (ValueError, RecursionError) as exc:
            self.error(str(exc), **meta)
            return []
        records = []
        for index, item in enumerate(items):
            try:
                if not isinstance(item, dict):
                    raise ValueError("device 元素非对象")
                mac = target_mac(item.get("mac"), self.config["devices"])
            except ValueError as exc:
                self.error(str(exc), index=index, **meta)
                continue
            if mac:
                info = dict(meta, mac=mac, index=index, taskId=item.get("taskId"), pkgSeq=item.get("pkgSeq"))
                records.append(self._record(channel, item, info))
            elif channel in ("connect_command", "connect_response", "sleep_sync"):
                other = normalize_mac(item["mac"])
                if other not in self.config["devices"]["exclude"]:
                    count_outside(self.outside, other, channel, item, meta["received_at"])
        return records

    def _record(self, channel, item, meta):
        problems = []
        parsed = None
        length_error = False
        try:
            if channel == "broadcast":
                parsed = parse_broadcast(item.get("adv", ""), item.get("scan", ""))
            elif channel == "connected_data":
                order = self.config["connected_data_assertions"]["ahi_byte_order"]
                parsed = parse_connected(item.get("data"), order)
            elif channel == "sleep_sync":
                problems = packet_errors(item, self.config["sleep_sync_assertions"])
            else:
                parsed = item
        except ValueError as exc:
            problems.append(str(exc))
            length_error = isinstance(exc, LengthError)
        row = dict(meta, item=item, parsed=parsed, errors=problems, length_error=length_error)
        self.devices[meta["mac"]][channel].append(row)
        if self.config["report"]["save_parsed_data"]:
            self._save(channel, row)
        if self.config["report"]["save_failure_details"]:
            for reason in problems:
                self._save("error", dict(meta, reason=reason))
        return row


def count_outside(summary, mac, channel, item, at):
    """只记录非目标设备的交互计数，不保存载荷，也不参与验收。"""
    counts = summary.setdefault(mac, dict(connect_command=0, connect_response=0, sleep_sync=0,
                                          items=0, first_at=at, last_at=at))
    counts["last_at"] = at
    counts[channel] += 1
    if channel == "sleep_sync" and isinstance(item.get("syncData"), list):
        counts["items"] += len(item["syncData"])
