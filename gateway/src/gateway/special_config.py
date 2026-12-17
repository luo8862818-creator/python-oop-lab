"""专项配置仅向脚本开放指定的标量，网络切换由现场工具操作。"""
from statistics import median
from time import time

from .config_set import ConfigSet, CheckFailed, differences, save_backup
from .console import emit
from .mqtt.executor import TransportError

PERIOD = {"C01": 0, "C02": -1, "C03": "abc"}


class SpecialConfig(ConfigSet):
    writable = ConfigSet.writable | {"scan_report_time"}

    def __init__(self, session, p, notes, confirm):
        self.key, self.notes, self.confirm = p["key"], notes, confirm
        patch = {}
        if self.key in PERIOD:
            patch = {"scan_report_time": PERIOD[self.key]}
        elif self.key == "C05":
            patch = {"filter_rssi": 70, "net_log_level": 9}
        elif self.key in ("C06", "C07"):
            patch = {"filter_rssi": 60}
        row = dict(id=self.key, name=self.key, expect="observe", override=patch)
        super().__init__(session, row, p["usb"], p["timeout"], save_original=save_backup)
        self.intervals = []
        self.broadcast = "VS/UPLINK/GE/BROADCAST/" + self.mac

    def window(self, stage, limit=None):
        emit(stage)
        events = self.session.observe(self.broadcast, 2 if limit is not None else 0, 12)
        valid = [e for e in events if not e["retained"] and not e["dup"]
                 and (e["payload"] or {}).get("usbmac") == self.mac]
        times = [e["arrival"] for e in valid]
        intervals = [round(b-a, 3) for a, b in zip(times, times[1:])]
        measured = median(intervals) if intervals else None
        baseline = self.intervals[0] if self.intervals else None
        delta = round(measured - baseline, 3) if measured is not None and baseline is not None else None
        self.intervals.append(measured)
        self.notes.append(dict(stage=stage, count=len(times), intervals=intervals,
                               median_seconds=measured, delta_from_baseline_seconds=delta))
        if limit is not None:
            try:
                samples = [d["rssi"] for e in valid for d in e["payload"]["device"]]
                if any(type(v) not in (int, str) for v in samples):
                    raise ValueError
                values = [int(v) for v in samples]
            except (KeyError, TypeError, ValueError):
                raise CheckFailed("广播 RSSI 格式异常") from None
            if not values:
                raise CheckFailed("未收到可验证的 RSSI 样本", "UNVERIFIED")
            self.check(f"{len(values)} 个 RSSI 样本", f"最低 {min(values)}，阈值 -{limit}", min(values) >= -limit)
            if min(values) < -limit:
                raise CheckFailed("存在低于回读阈值的广播")
        return len(times)

    def network(self):
        before = self.read("原始 GET")
        if not isinstance(before.get("mqtt_server"), dict) or not before["mqtt_server"]:
            raise CheckFailed("缺少 mqtt_server 回读，不能核对恢复", "BLOCKED")
        target = "端口 65536" if self.key == "C04" else "不可达测试地址"
        self.report["restore"] = "FAILED"
        try:
            if self.confirm(f"已备份原参数并具备本地恢复能力，请用现场工具设置{target}并记录响应"):
                try:
                    after = self.read("异常设置后 GET")
                    self.notes.append(dict(stage="异常设置后", changed=differences(before, after),
                                           broker_changed=before["mqtt_server"] != after.get("mqtt_server")))
                except CheckFailed as exc:
                    self.notes.append("原连接无法查询：" + str(exc))
        finally:
            emit("请使用本地工具恢复原 Broker，确认设备已上线。")
            if self.confirm("已完成恢复，重新 GET 核对"):
                final = self.read("现场恢复后 GET")
                self.report["remaining"] = differences(before, final)
                if not self.report["remaining"]:
                    self.report["restore"] = "VERIFIED"
        if self.report["restore"] != "VERIFIED":
            raise CheckFailed("未确认恢复，立即检查原 Broker")
        raise CheckFailed("配置已恢复，实际 Broker 与异常响应请对照现场日志", "UNVERIFIED")

    def test(self):
        if self.key in ("C04", "C08"):
            return self.network()
        self.snapshot()
        if self.key == "C05" and self.original["filter_rssi"] == 70:
            raise CheckFailed("原 RSSI 已为 70，无法判断部分写入", "BLOCKED")
        if self.key in PERIOD or self.key in ("C06", "C07"):
            self.session.subscribe(self.broadcast)
        if self.key in PERIOD and self.window("原始广播 12 秒") < 2:
            raise CheckFailed("基线广播不足两条，无法比较间隔，未修改", "BLOCKED")
        if self.key == "C06":
            tasks = []
            for value in (60, 75, 85):
                cmd = self.command("set", {"filter_rssi": value})
                self.dirty = True
                tasks.append(self.session.publish(**cmd["request"], match=cmd["match"], timeout=cmd["timeout"]))
            replies = [self.session.wait_response(t) for t in tasks]
            order = {t.internal_id: i for i, t in enumerate(tasks, 1)}
            received = [order[e["candidates"][0]] for e in self.session.records((0, 0)).events
                        if e["kind"] == "MATCHED" and len(e["candidates"]) == 1
                        and e["candidates"][0] in order]
            self.notes.append(dict(stage="连续 SET", values=[60, 75, 85], replies=replies,
                                   request_ids=[t.payload["taskId"] for t in tasks],
                                   response_order=received, missing=sorted(set(order.values()) - set(received)),
                                   out_of_order=received != sorted(received)))
        else:
            if self.key == "C07":
                if self.original["filter_rssi"] == 60:
                    self.patch["filter_rssi"] = 75
                emit("准备在 SET 成功提示出现时立即断开网关电源。")
            reply = self.exchange("SET", self.command("set", self.patch))
            if self.key == "C07":
                if reply["result"] != 1:
                    raise CheckFailed("SET 被拒绝，不要断电")
                accepted = time()
                confirmed = self.confirm("SET 成功！立即断电，再上电，待网关恢复后确认")
                self.notes.append(dict(stage="人工断电与上电", confirmed=confirmed,
                                       confirmation_elapsed_seconds=round(time() - accepted, 3)))
                if not confirmed:
                    raise CheckFailed("未确认断电恢复", "UNVERIFIED")
            self.notes.append(dict(request=self.patch, result=reply["result"]))
        after = self.read("设置后 GET")
        changed = differences(self.before, after)
        self.report.update(changed=changed, readback={k: after.get(k) for k in self.patch})
        if not self.patch.keys() <= after.keys():
            raise CheckFailed("回读缺少待验证字段")
        self.notes.append(dict(original=self.original, readback={k: after.get(k) for k in self.patch},
                               changed=changed))
        if set(changed) - self.patch.keys():
            raise CheckFailed("出现未指定字段变更：" + "、".join(changed))
        self.check("未指定字段", "保持不变", True)
        if self.key == "C06":
            for task in tasks:
                if task.status != "RECEIVED":
                    raise CheckFailed(task.reason or "连续 SET 未收到有效响应", task.status)
            if any(not r or r.get("action") != "set" or type(r.get("result")) is not int
                   or r["result"] != 1 for r in replies):
                raise CheckFailed("连续 SET 存在拒绝、异常或未收到响应")
            self.check("连续三次 SET", "均成功", True)
            if type(after.get("filter_rssi")) is not int:
                raise CheckFailed("最终回读 RSSI 类型异常")
            if after.get("filter_rssi") != 85:
                raise CheckFailed("最终回读与最后一次设置 85 不同，需确认处理顺序", "UNVERIFIED")
            self.window("设置后广播 12 秒", 85)
            reason = "三次 SET 均成功，最终回读 85，未观测到低于阈值的广播"
        elif self.key == "C05":
            partial = 0 < len(changed) < len(self.patch)
            self.notes.append(dict(partial=partial, fields={
                k: "保持原值" if k not in changed else "写入目标值" if after[k] == v else "其他值"
                for k, v in self.patch.items()}))
            if partial:
                raise CheckFailed(f"SET 返回 {reply['result']}，仅部分写入：" + "、".join(changed), "UNVERIFIED")
            if changed or reply["result"]:
                raise CheckFailed("混合写入存在变化或被接受，需确认原子性策略", "UNVERIFIED")
            reason = "混合写入被整体拒绝，所有字段均未变化"
        elif self.key == "C07":
            if type(after.get("filter_rssi")) is not int:
                raise CheckFailed("上电后 RSSI 回读类型异常")
            persisted = after.get("filter_rssi") == self.patch["filter_rssi"]
            self.notes.append(dict(persisted=persisted))
            if not self.window("上电后广播 12 秒"):
                raise CheckFailed("上电后未观测到广播", "UNVERIFIED")
            if not persisted:
                raise CheckFailed("上电后未保留新值，需确认断电保存策略", "UNVERIFIED")
            reason = "上电后配置保留且已收到广播"
        else:
            count = self.window("设置后广播 12 秒")
            if reply["result"]:
                raise CheckFailed("网关接受了特殊周期，请核对实际周期和取值策略", "UNVERIFIED")
            if changed:
                raise CheckFailed("SET 被拒绝但读回已变化")
            if count < 2:
                raise CheckFailed("SET 被拒绝且回读未变，广播不足两条，无法比较间隔", "UNVERIFIED")
            self.check("拒绝后回读与广播", "配置未变且仍有广播", True)
            reason = "网关拒绝设置，回读未变且广播继续。仅验证拒绝后的行为"
        self.report.update(status="PASS", reason=reason)

    def restore(self):
        super().restore()
        if self.dirty and self.key in PERIOD and self.window("恢复后广播 12 秒") < 2:
            if self.report["status"] == "PASS":
                self.report.update(status="UNVERIFIED", reason="原值已恢复，广播不足两条，无法比较恢复后间隔")
            else:
                self.report["reason"] += "，恢复后广播间隔证据不足"


def run_config(session, p, notes, confirm):
    case = SpecialConfig(session, p, notes, confirm)
    try:
        return case.run()
    except (KeyboardInterrupt, EOFError):
        case.report.update(status="ERROR", reason="人工中止，请核对恢复状态")
    except (TransportError, ValueError, OSError) as exc:
        case.report.update(status="ERROR", reason=str(exc))
    return case.report
