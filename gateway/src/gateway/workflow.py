"""声明式单步执行。网络会话、模拟器和人工确认均由入口注入。"""
import re
from copy import deepcopy
from time import monotonic, sleep, time

from bedband.protocol.mac_utils import normalize_mac
from utils.variable import extract_value, replace_variables

from .config_loader import ROOT, positive
from .console import detail, emit
from .mqtt.executor import TransportError
from .protocol import ota
from .report.report_generator import redact
from .yaml_cases import build_case, check_keys, read_yaml
from .yaml_runner import check_rule, validate_rules, verdict


def load_flows(root=ROOT):
    flows = {}
    for path in sorted((root / "cases/flows").glob("*.yaml")):
        for row in read_yaml(path):
            check_keys(row, ("id", "name", "steps"))
            if row["id"] in flows or not isinstance(row["steps"], list) or not row["steps"]:
                raise ValueError(f"{path.name} 编号重复或 steps 无效")
            flows[row["id"]] = row
    return flows


def expand(value, variables):
    """完整占位符保留提取值类型，字符串拼接沿用项目工具。"""
    if isinstance(value, dict):
        return {k: expand(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, variables) for v in value]
    if isinstance(value, str):
        token = re.fullmatch(r"\${(\w+)}", value)
        if token and token[1] in variables:
            return deepcopy(variables[token[1]])
        names = set(re.findall(r"\${(\w+)}", value))
        if names - variables.keys() - {"taskId", "mac", "usbmac", "url", "absent_mac"}:
            raise ValueError("引用了未提取的变量")
        return replace_variables(value, {k: variables.get(k, "${" + k + "}") for k in names})
    return value


def expanded_steps(steps):
    """把重复请求展开成有独立名称、耗时和判定的发布与等待步骤。"""
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"repeat"}:
            yield step
            continue
        options = step["repeat"]
        if not isinstance(options, dict) or set(options) != {"count", "publish"}:
            yield step
            continue
        count, spec = options["count"], options["publish"]
        if type(count) is not int or count < 1 or not isinstance(spec, dict) or "as" not in spec:
            yield step
            continue
        for i in range(1, count + 1):
            name = f"{spec['as']}_{i}"
            yield {"publish": dict(spec, **{"as": name})}
            yield {"wait_response": {"task": name}}


class StopFlow(Exception):
    def __init__(self, status, reason):
        self.status = status
        super().__init__(reason)


def check_route(req, mac, allowed, device=None):
    """检查最终展开的报文，不能依靠模板名称判断是否只读。"""
    topic = req["topic"]
    payload = req["payload"]
    if topic == f"VS/DOWNLINK/GE/CONFIG/{mac}":
        if (req["response_topic"] != f"VS/UPLINK/GE/CONFIG/RSP/{mac}"
                or payload.get("action") != "get" or payload.get("usbmac") != mac
                or set(payload) - {"usbmac", "taskId", "action"}):
            raise ValueError("通用实机 CONFIG 只接受本机 GET，修改请使用 SET 专项")
        return
    if (not allowed or not re.fullmatch(r"[A-Z][A-Z0-9_]*", allowed)
            or allowed in {"CONFIG", "OTA", "REBOOT", "RESET", "RESET_WIFI", "RESET_ALL"}
            or topic != f"VS/DOWNLINK/GE/{allowed}/{mac}"
            or not req["response_topic"].startswith("VS/UPLINK/GE/")
            or not req["response_topic"].endswith("/" + mac)
            or any(c in req["response_topic"] for c in "+#")
            or payload.get("usbmac", mac) != mac):
        raise ValueError("请核对本机主题和 --allow-command，OTA、SET 和重启须走专项入口")
    if allowed == "CONNECT":
        data = payload.get("data")
        if (not device or not isinstance(data, dict) or data.get("usbmac") != mac
                or normalize_mac(data.get("mac")) != device):
            raise ValueError("CONNECT 的网关和外设须与本地 gateway.usbmac、gateway.mac 一致")


class Workflow:
    def __init__(self, session, *, simulate=None, manual=None, live_config=None, allowed=None):
        if (simulate is None) == (live_config is None):
            raise ValueError("必须且只能选择模拟器或实机配置")
        self.live = live_config is not None
        self.allowed = allowed
        self.session = session
        self.simulate = simulate
        self.manual = manual
        self.variables = {}
        self.tasks = {}
        self.values = {}
        self.done = set()
        self.unverified = False
        self.config = read_yaml(ROOT / "config/templates.yaml")
        if self.live:
            self.config["usbmac"] = live_config["gateway"]["usbmac"]
            device = live_config["gateway"].get("mac")
            self.config["mac"] = normalize_mac(device) if device else None
            self.timeout = live_config["response_timeout_seconds"]

    def publish(self, spec):
        check_keys(spec, ("as", "template"),
                   ("mock", "override", "delete", "match", "timeout", "expect", "group",
                    "assertions", "device_expect", "final_match"))
        name = spec["as"]
        if not isinstance(name, str) or not name.isidentifier() or name in self.tasks:
            raise ValueError("任务名无效或已使用")
        is_ota = spec["template"] in ("SM02", "SC02")
        if is_ota:
            if self.live:
                raise ValueError("实机 OTA 请使用 OTA 专项编号和 --ota")
            row = dict(commands=[{k: v for k, v in spec.items() if k != "as"}])
            cmd = ota.prepare(row)[0]
            cmd["timeout"] = spec.get("timeout", 3)
        else:
            if "group" in spec or "device_expect" in spec or "expect" in spec:
                raise ValueError("普通指令使用 assertions，不支持 OTA 专属参数")
            row = {k: v for k, v in spec.items() if k != "as"}
            row.update(id=name, name=name)
            if spec["template"] == "config_get":
                row.setdefault("assertions", [{"field": "result", "op": "==", "value": 1}])
                if self.live:
                    row.setdefault("timeout", self.timeout)
            if self.live:
                row.pop("mock", None)
            cmd = build_case(row, self.config)
            validate_rules(cmd["assertions"])
            if self.live:
                check_route(cmd["request"], self.config["usbmac"], self.allowed, self.config["mac"])
            elif cmd["generic"] and not isinstance(cmd["mock"], dict) and cmd["mock"] != "silence":
                raise StopFlow("BLOCKED", "自定义指令离线测试需提供 mock 响应映射")
        req = cmd["request"]
        if self.live and not self.tasks:
            self.session.connect()
        self.session.subscribe(req["response_topic"])
        if not self.live:
            self.simulate(cmd["mock"], cmd)
        task = self.session.publish(**req, match=cmd["match"], timeout=cmd["timeout"],
                                    final_match={"msgType": "result"} if is_ota else cmd["final_match"],
                                    response_macs=cmd.get("response_macs", ()))
        self.tasks[name] = task, cmd, is_ota
        self.values[name] = dict(request=task.payload, internal_id=task.internal_id)
        if not task.submitted:
            raise TransportError(task.reason)
        return dict(self.values[name], topic=task.topic, submitted=True)

    def receive(self, args):
        check_keys(args, ("task",), ("where", "timeout", "expect_status"))
        name = args["task"]
        task, cmd, is_ota = self.tasks[name]
        if "where" in args:
            where = args["where"]
            if not isinstance(where, dict) or not where or "expect_status" in args:
                raise ValueError("where 需要非空字段映射")
            key = next(iter(where))
            data = self.session.wait_progress(task, key, where[key], args.get("timeout", cmd["timeout"]),
                                              where=where)
            if data is None:
                raise StopFlow("ERROR" if task.status == "ERROR" else "TIMEOUT",
                               task.reason or "未观察到指定中间报文")
            self.values[name]["progress"] = data
            return data
        if "timeout" in args:
            raise ValueError("最终响应超时请在 publish 中设置")
        self.session.wait_response(task)
        result = ota.evaluate(cmd, task) if is_ota else verdict(cmd, task)
        self.values[name].update(response=task.final, verdict=result, status=task.status)
        self.done.add(name)
        wanted = args.get("expect_status", "PASS")
        if wanted not in ("PASS", "ERROR", "TIMEOUT", "UNVERIFIED"):
            raise ValueError("expect_status 不允许绕过协议断言")
        if result["status"] != wanted:
            status = result["status"] if result["status"] != "PASS" else "FAIL"
            raise StopFlow(status, result["reason"] or f"期望 {wanted}，实际 {result['status']}")
        self.unverified |= wanted == "UNVERIFIED"
        return dict(response=task.final, verdict=result)

    def execute(self, op, args):
        if op == "repeat":
            raise ValueError("repeat 需要正整数 count 和带 as 的 publish")
        if op == "publish":
            return self.publish(args)
        if op == "parallel":
            if not isinstance(args, list) or len(args) < 2:
                raise ValueError("parallel 需要至少两条发布指令")
            return [self.publish(spec) for spec in args]
        if op == "wait_response":
            return self.receive(args)
        if op == "collect_responses":
            check_keys(args, ("task", "seconds"))
            name = args["task"]
            events = self.session.collect(self.tasks[name][0], args["seconds"])
            self.values[name]["collected"] = [e["payload"] for e in events]
            return dict(count=len(events), messages=events)
        if op == "extract":
            check_keys(args, ("field", "as"))
            name = args["as"]
            if not isinstance(name, str) or not name.isidentifier() or name in (
                    "taskId", "usbmac", "url", "mac", "absent_mac"):
                raise ValueError("变量名无效或为保留字")
            value = extract_value(redact(self.values), args["field"])
            self.variables[name] = value
            return {name: value}
        if op == "assert":
            validate_rules(args)
            for rule in args:
                if not check_rule(rule, {}, self.values):
                    raise AssertionError(f"{rule['field']} {rule['op']} 断言失败")
            return dict(passed=len(args))
        if op == "wait":
            check_keys(args, (), ("seconds", "ready"))
            if len(args) != 1:
                raise ValueError("wait 只允许 seconds 或 ready 其中一项")
            if "seconds" in args:
                sleep(positive(args["seconds"], "seconds"))
            elif not self.session.wait_ready(positive(args["ready"], "ready")):
                raise StopFlow("ERROR", "MQTT 未恢复")
            return args
        if op == "manual":
            check_keys(args, ("prompt",))
            emit(args["prompt"])
            if not self.manual or not self.manual(args["prompt"]):
                raise StopFlow("BLOCKED", "未确认人工操作")
            return dict(confirmed=True)
        raise ValueError(f"未知操作 {op}")

    def run(self, row):
        steps = []
        status, reason = "PASS", ""
        for number, raw in enumerate(expanded_steps(row["steps"]), 1):
            start = monotonic()
            record = dict(number=number, started_at=time(), input=raw, output=None, status="PASS")
            steps.append(record)
            try:
                if not isinstance(raw, dict) or len(raw) != 1:
                    raise ValueError("每步只允许一个操作")
                op, args = next(iter(raw.items()))
                record["op"] = op
                record["input"] = expand(args, self.variables)
                detail(f"[步骤 {number}] {op}")
                if number == 1 and not self.live:
                    self.session.connect()
                record["output"] = self.execute(op, record["input"])
            except (StopFlow, TransportError, AssertionError, KeyError, ValueError, TypeError) as exc:
                status = exc.status if isinstance(exc, StopFlow) else (
                    "ERROR" if isinstance(exc, TransportError) else "FAIL")
                reason = f"步骤 {number} · {exc}"
                record.update(status=status, output={"reason": reason})
                break
            finally:
                record["elapsed"] = monotonic() - start
        if status == "PASS":
            if not self.tasks or self.done != self.tasks.keys():
                status, reason = "UNVERIFIED", "存在未验收任务或未发布任何指令"
            elif self.unverified:
                status, reason = "UNVERIFIED", "存在无法确认归属的响应"
        business = {v["verdict"]["business"] for v in self.values.values() if "verdict" in v}
        return dict(command="YAML 多步骤", mode="LIVE" if self.live else "OFFLINE", name=row["name"], steps=steps,
                    status=status, reason=reason, tasks_by_name=self.values,
                    business=next(iter(business)) if len(business) == 1 else "MIXED" if business else "UNKNOWN")
