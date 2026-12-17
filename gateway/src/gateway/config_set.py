"""V1.6 §3.1.6–7。一个场景完成快照、修改、回读和恢复。"""
import json
from time import monotonic, time
from uuid import uuid4

from bedband.protocol.mac_utils import normalize_mac

from .config_loader import ROOT, positive
from .console import detail
from .mqtt.executor import TransportError
from .protocol.config import RANGES, evaluate
from .yaml_cases import build_command, check_keys, paths, read_yaml
from .yaml_runner import check_rule, equal, validate_rules

META = {"taskId", "usbmac", "action"}
ROUTE = "VS/DOWNLINK/GE/CONFIG/"
RESPONSE = "VS/UPLINK/GE/CONFIG/RSP/"


def scenarios():
    cases = {}
    for path in sorted((ROOT / "cases/config").glob("*.yaml")):
        for row in read_yaml(path):
            check_keys(row, ("id", "name", "override", "expect"),
                       ("delete", "assertions", "verify", "timeout"))
            if not isinstance(row["id"], str) or not row["id"] or row["id"] in cases:
                raise ValueError("CONFIG SET ID 无效或重复")
            cases[row["id"]] = row
    return cases


def select_live(enabled, ids, worker=False):
    if not enabled:
        return None
    if worker:
        raise ValueError("不允许并行 worker 修改网关配置")
    cases = scenarios()
    if not ids or len(ids) != 1 or ids[0] not in cases:
        raise ValueError("必须用 --config-case 唯一指定 SET 编号")
    return cases[ids[0]]


def save_backup(case_id, mac, original, directory=ROOT / "reports/config/backups"):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid4()}.json"
    data = dict(case_id=case_id, usbmac=mac, saved_at=time(), original=original)
    with path.open("x", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    return path


def valid_original(key, value):
    low, high = RANGES[key]
    return type(value) is int and low <= value <= high


def differences(before, after):
    return sorted(k for k in before.keys() | after.keys()
                  if k not in META | {"result"} and
                  (k not in before or k not in after or not equal(before[k], after[k])))


class CheckFailed(Exception):
    def __init__(self, reason, status="FAIL"):
        super().__init__(reason)
        self.status = status


class ConfigSet:
    writable = set(RANGES)

    def __init__(self, session, row, usbmac, timeout, *, save_original=None):
        self.session, self.row = session, row
        self.mac = normalize_mac(usbmac)
        self.timeout = positive(row.get("timeout", timeout), "timeout")
        self.templates = read_yaml(ROOT / "config/templates.yaml")["templates"]
        self.save_original = save_original
        self.report = dict(command="CONFIG SET", name=row["name"], status="ERROR", reason="",
                           business="UNKNOWN", steps=[], checks=[], restore="NOT_NEEDED")
        if row["expect"] not in ("accepted", "rejected", "observe"):
            raise ValueError("未知 SET 预期")
        for key in ("assertions", "verify"):
            if key in row:
                validate_rules(row[key])
        fields = row["override"]
        if not isinstance(fields, dict) or not fields.keys() <= self.writable:
            raise ValueError("仅允许 CONFIG 数值测试字段，禁止修改网络、凭据、重启或路由")
        delete = paths(row.get("delete", []), "delete")
        if not set(delete) <= (META | fields.keys()):
            raise ValueError("删除字段无效")
        self.patch = {k: v for k, v in fields.items() if k not in delete}
        self.delete = META.intersection(delete)
        if "taskId" in self.delete and self.delete != {"taskId"}:
            raise ValueError("缺少 taskId 时需要保留 usbmac 和 action")
        self.original = {}
        self.before = {}
        self.dirty = False

    def command(self, action, fields=None, delete=()):
        variables = dict(usbmac=self.mac, taskId=str(uuid4()))
        expected = dict(variables, action=action, **(fields or {}))
        for key in delete:
            del expected[key]
        match = [k for k in ("taskId", "usbmac") if k in expected]
        if "taskId" not in expected:
            match.append("action")
        cmd = build_command(self.templates["config_" + action],
                            dict(override=fields or {}, delete=list(delete), match=match,
                                 timeout=self.timeout), dict(variables))
        request = cmd["request"]
        if (request["topic"] != ROUTE + self.mac or request["response_topic"] != RESPONSE + self.mac
                or not equal(request["payload"], expected)):
            raise ValueError("模板与 CONFIG 请求不一致，已阻止发布")
        return cmd

    def exchange(self, label, cmd):
        request = cmd["request"]
        steps = self.report["steps"]
        step = dict(number=len(steps) + 1, op=label, started_at=time(), status="ERROR",
                    input=request, output=None)
        steps.append(step)
        detail(f"[{step['number']}] {label}")
        start = monotonic()
        try:
            self.session.connect()
            self.session.subscribe(request["response_topic"])
            if label == "SET":
                self.dirty = True
            task = self.session.publish(**request, timeout=cmd["timeout"], match=cmd["match"])
            data = self.session.wait_response(task)
            step["output"] = data
            if task.status != "RECEIVED":
                if label == "SET" and task.status == "TIMEOUT" and "action" in self.delete:
                    for event in self.session.records((0, 0)).events:
                        payload = event["payload"] or {}
                        if (event["arrival"] >= task.start and event["topic"] == task.response_topic
                                and not event["retained"] and not event["dup"] and not payload.get("taskId")
                                and payload.get("usbmac") == self.mac and equal(payload.get("result"), 0)):
                            raise CheckFailed("收到无 taskId 的失败响应，无法确认归属", "UNVERIFIED")
                raise CheckFailed(task.reason, task.status)
            if request["payload"].get("action") == "get":
                result = evaluate(task)
                if result["status"] != "PASS":
                    raise CheckFailed(result["reason"])
            elif request["payload"].get("action") == "reboot":
                if (data.get("action") != "reboot" or type(data.get("result")) is not int
                        or data["result"] != 1):
                    raise CheckFailed("重启响应 action 或整数 result 不符合协议")
            else:
                if (type(data.get("result")) is not int or data["result"] not in (0, 1)
                        or data.get("action") != "set" or data.get("usbmac") != self.mac):
                    raise CheckFailed("SET 响应 action、usbmac 或整数 result 不符合协议")
                if label == "恢复 SET" and data["result"] != 1:
                    raise CheckFailed("网关拒绝恢复")
            step["status"] = "PASS"
            return data
        except CheckFailed as exc:
            step.update(status=exc.status, reason=str(exc))
            raise
        except TransportError as exc:
            step["reason"] = str(exc)
            raise CheckFailed(str(exc), "ERROR") from exc
        finally:
            step["elapsed"] = monotonic() - start

    def read(self, label):
        return self.exchange(label, self.command("get"))

    def check(self, field, op, passed):
        self.report["checks"].append(dict(field=field, op=op, passed=passed))
        detail(f"{'✓' if passed else '[FAIL]'} {field} {op}")

    def snapshot(self, *, require_change=True):
        self.before = self.read("原始 GET")
        for key in self.patch:
            value = self.before.get(key)
            valid = (type(value) is int and value > 0 if key in ("env_report_interval", "scan_report_time")
                     else valid_original(key, value))
            if not valid:
                raise CheckFailed(f"{key} 缺失或原值无法安全恢复，未下发 SET", "BLOCKED")
            self.original[key] = self.before[key]
        self.report["original"] = self.original
        if require_change and self.row["expect"] == "accepted" and self.patch and equal(self.original, self.patch):
            raise CheckFailed("目标值与当前配置相同，无法验证实际变更", "UNVERIFIED")
        if self.save_original:
            try:
                path = self.save_original(self.row["id"], self.mac, self.original)
            except OSError as exc:
                raise CheckFailed("原始配置备份写入失败，未下发 SET", "BLOCKED") from exc
            self.report["backup"] = str(path)
            detail(f"原始配置已备份 {path}")

    def test(self):
        cmd = self.command("set", self.patch, self.delete)
        self.snapshot()
        try:
            response = self.exchange("SET", cmd)
        except CheckFailed as exc:
            if exc.status != "UNVERIFIED" or "action" not in self.delete:
                raise
            response = None
        after = self.read("SET 后 GET")
        changed = differences(self.before, after)
        self.report["changed"] = changed
        self.report["readback"] = {k: after.get(k) for k in self.patch}
        if response is None:
            if changed:
                raise CheckFailed("无可靠响应且配置发生变化：" + "、".join(changed))
            raise CheckFailed("收到无 taskId 的失败响应，回读未变，无法确认归属", "UNVERIFIED")
        self.report["business"] = "SUCCESS" if response["result"] else "FAILED"
        self.dirty = bool(changed) or bool(response["result"] and self.original)
        expected = self.row["expect"]
        if expected != "observe":
            self.check("SET.result", "符合预期", response["result"] == int(expected == "accepted"))
            for key in self.patch:
                value = self.patch[key] if expected == "accepted" else self.original[key]
                self.check(key, "读回一致", key in after and equal(after[key], value))
        self.check("未指定字段", "保持不变", not set(changed).difference(self.patch))
        for name, data in (("assertions", response), ("verify", after)):
            for rule in self.row.get(name, []):
                self.check(name + "." + rule["field"], rule["op"],
                           check_rule(rule, cmd["request"]["payload"], data))
        failed = [c["field"] for c in self.report["checks"] if not c["passed"]]
        if failed:
            raise CheckFailed("校验失败：" + "、".join(failed))
        if "taskId" in self.delete:
            raise CheckFailed("请求缺少 taskId，不能唯一关联响应", "UNVERIFIED")
        if expected == "observe":
            reason = "仅部分写入：" + "、".join(changed) if 0 < len(changed) < len(self.patch) else "混合写入策略待确认"
            raise CheckFailed(reason, "UNVERIFIED")
        self.report["status"] = "PASS"

    def restore(self):
        if not self.dirty:
            return
        self.report["restore"] = "FAILED"
        error = ""
        if self.original:
            try:
                self.exchange("恢复 SET", self.command("set", self.original))
            except CheckFailed as exc:
                error = str(exc)
        final = self.read("恢复后 GET")
        remaining = differences(self.before, final)
        self.report["remaining"] = remaining
        if remaining:
            raise CheckFailed("仍有配置差异：" + "、".join(remaining))
        self.report["restore"] = "VERIFIED"
        if error:
            raise CheckFailed("恢复响应异常，但 GET 已确认原值：" + error)

    def run(self):
        try:
            self.test()
        except CheckFailed as exc:
            self.report.update(status=exc.status, reason=str(exc))
        except KeyboardInterrupt:
            self.report.update(status="ERROR", reason="人工中断")
            raise
        finally:
            self.report["test_status"] = self.report["status"]
            try:
                self.restore()
            except (CheckFailed, ValueError) as exc:
                self.report.update(status="FAIL", reason=(self.report["reason"] + "；恢复检查：" + str(exc)).strip("；"))
        return self.report
