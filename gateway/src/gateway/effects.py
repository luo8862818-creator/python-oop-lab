"""V1.6 §3.1.1、3.1.6～8、3.1.11～12：配置生效与持久化。"""
import re
from time import monotonic, sleep, time
from uuid import uuid4

from bedband.protocol.mac_utils import normalize_mac

from .config_loader import ROOT, positive
from .config_set import ConfigSet, CheckFailed, differences, valid_original
from .console import emit
from .mqtt.executor import TransportError
from .yaml_cases import check_keys, read_yaml
from .yaml_runner import equal

PARAMS = {
    "rssi": "rule relaxed strict margin_db min_samples settle window offline",
    "switch": "interval min_samples settle window",
    "period": "intervals tolerance_seconds min_samples settle",
    "reboot": "override probe_timeout probe_interval recovery_timeout min_outage_probes",
}


def scenarios():
    rows = {}
    for row in read_yaml(ROOT / "cases/effects/behavior.yaml"):
        kind = row.get("kind")
        if kind not in PARAMS or row.get("id") in rows:
            raise ValueError("未知观测类型或重复编号")
        check_keys(row, ["id", "name", "kind", *PARAMS[kind].split()])
        rows[row["id"]] = row
    return rows


def select_live(ids, *, allow_set, allow_reboot, worker=False, conflict=False):
    if not ids:
        return None
    rows = scenarios()
    if len(ids) != 1 or ids[0] not in rows or conflict or worker:
        raise ValueError("配置生效测试须单独指定一个有效编号，不可并行或与其他实机操作混用")
    row = rows[ids[0]]
    if not allow_set or (row["kind"] == "reboot" and not allow_reboot):
        raise ValueError("实际修改必须启用 --live-config-set，重启还必须启用 --live-reboot")
    if allow_reboot and row["kind"] != "reboot":
        raise ValueError("--live-reboot 只能用于重启持久化场景")
    return row


def integer(value, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"需要至少为 {minimum} 的整数")
    return value


def settings_for(row):
    kind = row["kind"]
    if kind == "reboot":
        patch = row["override"]
        if not isinstance(patch, dict) or not patch:
            raise ValueError("重启场景必须指定修改字段")
        integer(row["min_outage_probes"])
        for name in ("probe_timeout", "probe_interval", "recovery_timeout"):
            positive(row[name], name)
        return patch
    positive(row["settle"], "settle")
    count = integer(row["min_samples"], 2)
    if kind == "rssi":
        positive(row["window"], "window")
        margin = integer(row["margin_db"])
        if (row["rule"] != "signed_at_least_negative_threshold" or
                not valid_original("filter_rssi", row["relaxed"]) or
                not valid_original("filter_rssi", row["strict"]) or
                row["relaxed"] - row["strict"] < 2 * margin):
            raise ValueError("RSSI 对照阈值或判定规则无效")
        return {"filter_rssi": row["relaxed"]}
    if kind == "switch":
        period = integer(row["interval"])
        if positive(row["window"], "window") < period * count:
            raise ValueError("观测窗口过短")
    else:
        values = [integer(v) for v in row["intervals"]]
        tol = positive(row["tolerance_seconds"], "tolerance_seconds")
        if len(values) != 2 or abs(values[0] - values[1]) <= 2 * tol or tol >= min(values):
            raise ValueError("需要两个可区分的周期")
        period = values[0]
    return dict(env_report_enable=1, env_report_interval=period)


class EffectCase(ConfigSet):
    writable = ConfigSet.writable | {"env_report_interval"}

    def __init__(self, session, row, mac, timeout, *, devices=None, allow_reboot=False,
                 save_original=None, clock=monotonic, pause=sleep):
        self.kind = row["kind"]
        if self.kind == "reboot" and not allow_reboot:
            raise ValueError("未启用重启，禁止写入")
        patch = settings_for(row)
        super().__init__(session, dict(row, override=patch, expect="accepted"), mac, timeout,
                         save_original=save_original)
        for key, value in patch.items():
            if key == "env_report_interval":
                integer(value)
            elif not valid_original(key, value):
                raise ValueError("生效场景只允许合法参数")
        if self.kind == "rssi":
            self.strong = normalize_mac(devices["strong_mac"])
            self.weak = normalize_mac(devices["weak_mac"])
            if self.strong == self.weak:
                raise ValueError("强弱对照设备必须不同")
        self.clock, self.pause = clock, pause
        self.report.update(command="CONFIG 生效验证", observations=[])
        channel = "BROADCAST" if self.kind == "rssi" else "ENVIRONMENT/DATA"
        self.topic = f"VS/UPLINK/GE/{channel}/{self.mac}"

    def require(self, field, ok, status="FAIL"):
        self.check(field, "验证", ok)
        if not ok:
            raise CheckFailed(field, status)

    def verify(self, patch, data):
        wrong = [k for k, value in patch.items() if not equal(value, data.get(k))]
        unrelated = sorted(set(differences(self.before, data)) - patch.keys())
        self.report["readback"] = {k: data.get(k) for k in patch}
        self.require("配置回读一致" + " ".join(wrong), not wrong)
        self.require("未修改字段保持不变" + " ".join(unrelated), not unrelated)

    def apply(self, patch):
        response = self.exchange("SET", self.command("set", patch))
        self.report["business"] = "SUCCESS" if response["result"] else "FAILED"
        self.require("SET 返回成功", response["result"] == 1)
        self.verify(patch, self.read("SET 后 GET"))

    def window(self, label, seconds):
        steps = self.report["steps"]
        start = self.clock()
        output = dict(label=label, count=0, ignored=0)
        self.report["observations"].append(output)
        step = dict(number=len(steps)+1, op=label, input=dict(topic=self.topic,
                    settle=self.row["settle"], seconds=seconds), output=output,
                    started_at=time(), status="ERROR")
        steps.append(step)
        emit(f"[{len(steps)}] {label} · 观测 {seconds} 秒")
        valid = []
        try:
            events = self.session.observe(self.topic, self.row["settle"], seconds)
            for event in events:
                if event["topic"] != self.topic or event["retained"]:
                    output["ignored"] += 1
                    continue
                data = event["payload"]
                if not data or not isinstance(data.get("usbmac"), str):
                    raise CheckFailed("目标主题报文缺少有效 usbmac")
                if data["usbmac"] != self.mac:
                    output["ignored"] += 1
                    continue
                valid.append(event)
            output["count"] = len(valid)
            step["status"] = "PASS"
            return valid, output
        except CheckFailed:
            step["status"] = "FAIL"
            raise
        finally:
            step["elapsed"] = self.clock() - start

    def broadcasts(self):
        r = self.row
        for index, limit in enumerate((r["relaxed"], r["strict"], r["relaxed"])):
            self.apply({"filter_rssi": limit})
            events, out = self.window(f"RSSI 阈值 {limit}", r["window"])
            strong, weak = [], []
            out.update(strong=strong, weak=weak, violations=[])
            for event in events:
                devices = event["payload"].get("device")
                if not isinstance(devices, list) or len(devices) > 20:
                    raise CheckFailed("广播 device 格式或数量异常")
                seen = set()
                for d in devices:
                    try:
                        addr = normalize_mac(d.get("mac"))
                    except (ValueError, AttributeError):
                        raise CheckFailed("广播 MAC 非法") from None
                    raw = d.get("rssi")
                    if not isinstance(raw, str) or not re.fullmatch(r"-?[0-9]{1,3}", raw):
                        raise CheckFailed("广播 rssi 应为数字字符串")
                    value = int(raw)
                    if value < -limit:
                        out["violations"].append(dict(mac=addr, rssi=value))
                    if addr not in seen and not event["dup"]:
                        if addr == self.strong:
                            strong.append(value)
                        elif addr == self.weak:
                            weak.append(value)
                        seen.add(addr)
            self.require("无低于阈值的广播", not out["violations"])
            self.require("强信号对照可用", len(strong) >= r["min_samples"] and
                         min(strong) >= -r["strict"] + r["margin_db"], "BLOCKED")
            if index == 1:
                self.require("收紧后弱设备未出现", not weak, "UNVERIFIED")
            else:
                self.require("弱信号对照可用", len(weak) >= r["min_samples"] and
                             max(weak) <= -r["strict"] - r["margin_db"] and
                             min(weak) >= -r["relaxed"] + r["margin_db"], "BLOCKED")

    def environment(self):
        r = self.row
        periods = r.get("intervals")
        phases = [(1, p) for p in periods] if periods else [(e, r["interval"]) for e in (1, 0, 1)]
        for enabled, period in phases:
            patch = dict(env_report_enable=enabled, env_report_interval=period)
            self.apply(patch)
            tol = r.get("tolerance_seconds", 0)
            seconds = r.get("window", (period + tol) * r["min_samples"])
            events, out = self.window(f"环境上报 {enabled} · 周期 {period}s", seconds)
            out.update(enabled=enabled, period=period)
            for event in events:
                data = event["payload"]
                if not all(isinstance(data.get(k), str) and data[k].strip()
                           for k in ("temperature", "humidity")):
                    raise CheckFailed("环境报文缺少有效温湿度字符串")
            if not enabled:
                self.require("关闭后无环境报文", not events)
                self.verify(patch, self.read("静默结束确认网关可达"))
                continue
            events = [e for e in events if not e["dup"]]
            out["samples"] = len(events)
            gaps = [b["arrival"] - a["arrival"] for a, b in zip(events, events[1:])]
            out["intervals_seconds"] = [round(x, 4) for x in gaps]
            if periods:
                self.require(f"全部到达间隔符合 {period}±{tol}s",
                             bool(gaps) and all(abs(x-period) <= tol for x in gaps))
            self.require("环境报文样本充足", len(events) >= r["min_samples"])

    def reboot(self):
        r = self.row
        self.apply(self.patch)
        match = dict(taskId=str(uuid4()), usbmac=self.mac)
        request = dict(topic=f"VS/DOWNLINK/GE/REBOOT/{self.mac}",
                       response_topic=f"VS/UPLINK/GE/REBOOT/RSP/{self.mac}",
                       payload=dict(match, action="reboot"))
        error = None
        try:
            self.exchange("重启网关", dict(request=request, timeout=self.timeout, match=match))
        except CheckFailed as exc:
            error = exc
        # REBOOT 是一次性命令。即使响应丢失也要先等网关重新可达，避免在重启时恢复。
        end = self.clock() + r["recovery_timeout"]
        probes = dict(label="重启后探测", timeouts=0, recovered=False)
        self.report["observations"].append(probes)
        consecutive = 0
        while self.clock() < end:
            probe = self.command("get")
            probe["timeout"] = r["probe_timeout"]
            try:
                data = self.exchange("重启后 GET 探测", probe)
            except CheckFailed as exc:
                if exc.status != "TIMEOUT":
                    raise
                probes["timeouts"] += 1
                consecutive += 1
            else:
                if consecutive >= r["min_outage_probes"]:
                    probes["recovered"] = True
                    probes["consecutive_timeouts"] = consecutive
                    if error:
                        raise error
                    self.verify(self.patch, data)
                    return
                consecutive = 0
            self.pause(r["probe_interval"])
        if error:
            raise error
        if consecutive < r["min_outage_probes"]:
            raise CheckFailed("缺少网关重启的离线证据", "UNVERIFIED")
        raise CheckFailed("未能确认网关重新上线", "TIMEOUT")

    def test(self):
        self.snapshot(require_change=self.kind == "reboot")
        try:
            if self.kind == "reboot":
                self.reboot()
            else:
                self.session.subscribe(self.topic)
                if self.kind == "rssi":
                    self.broadcasts()
                else:
                    self.environment()
        except TransportError as exc:
            raise CheckFailed(str(exc), "ERROR") from exc
        self.report["status"] = "PASS"
