"""单条命令及声明式断言，连接生命周期由调用方管理。"""
from bedband.protocol.mac_utils import normalize_mac
from utils.assertions import assert_value
from utils.variable import find_value

from .mqtt.executor import TransportError
from .protocol.config import diagnostics
from .report.report_generator import redact
from .yaml_cases import check_keys

TYPES = {"int": int, "str": str, "bool": bool, "float": float,
         "list": list, "dict": dict, "null": type(None)}
OPS = {"==", "!=", ">", "<", "contains", "length", "not_empty", "exists", "type"}


def validate_rules(rules):
    if not isinstance(rules, list) or not rules:
        raise ValueError("assertions 需要非空列表")
    for rule in rules:
        check_keys(rule, ("field", "op"), ("value",))
        field, op = rule["field"], rule["op"]
        if not isinstance(field, str) or not all(field.split(".")):
            raise ValueError("field 必须是非空字段路径")
        if not isinstance(op, str) or op not in OPS:
            raise ValueError(f"{field} 的断言操作符无效")
        if ("value" in rule) != (op != "not_empty"):
            raise ValueError(f"{field} 仅 not_empty 不填写 value")
        expected = rule.get("value")
        if op == "type" and (not isinstance(expected, str) or expected not in TYPES):
            raise ValueError(f"{field} 的 type 需要 {list(TYPES)} 之一")
        if op == "exists" and type(expected) is not bool:
            raise ValueError(f"{field} 的 exists 需要 true 或 false")


def equal(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, list):
        return len(actual) == len(expected) and all(equal(a, b) for a, b in zip(actual, expected))
    if isinstance(actual, dict):
        return actual.keys() == expected.keys() and all(equal(actual[k], v) for k, v in expected.items())
    return actual == expected


def check_rule(rule, request, response):
    field, op, expected = rule["field"], rule["op"], rule.get("value")
    if field.startswith("request."):
        found, actual = find_value(request, field[8:])
    else:
        found, actual = find_value(response, field.removeprefix("response."))
    if op == "exists":
        return found is expected
    if not found:
        return False
    if op == "type":
        return type(actual) is TYPES[expected]
    if op in ("==", "!="):
        return equal(actual, expected) == (op == "==")
    if op in (">", "<") and (type(actual) not in (int, float) or type(expected) not in (int, float)):
        return False
    if op == "contains" and isinstance(actual, list):
        return any(equal(x, expected) for x in actual)
    if op == "length" and type(expected) is not int:
        return False
    try:
        assert_value(actual, op, expected)
    except (AssertionError, TypeError):
        return False
    return True


def verdict(case, task):
    result = dict(status=task.status, reason=task.reason, business="UNKNOWN", checks=[])
    if task.status != "RECEIVED":
        return result
    data = task.final
    code = data.get("result")
    reasons = []
    generic = case.get("generic", False)
    if generic and task.topic.startswith("VS/DOWNLINK/GE/CONNECT/"):
        requested = task.payload.get("data")
        try:
            if not isinstance(requested, dict) or normalize_mac(data.get("mac")) != normalize_mac(requested.get("mac")):
                reasons.append("CONNECT 响应外设不匹配")
        except ValueError:
            reasons.append("CONNECT 响应或请求 MAC 无效")
        if type(code) is not int or code not in (0, 1):
            reasons.append("CONNECT result 必须为整数 0 或 1")
        else:
            result["business"] = "SUCCESS" if code else "FAILED"
    elif not generic and (type(code) is not int or code not in (0, 1)):
        reasons.append("CONFIG result 必须为整数 0 或 1")
    elif not generic:
        result["business"] = "SUCCESS" if code else "FAILED"
        if code == 1:
            result["differences"] = diagnostics(data)
            for key in ("taskId", "usbmac", "action"):
                value = task.payload.get(key)
                if type(value) is not str or data.get(key) != value or (key == "action" and value != "get"):
                    reasons.append(f"GET 成功响应 {key} 不符合协议")
    has_expected_result = False
    for rule in case["assertions"]:
        field, op = rule["field"], rule["op"]
        passed = check_rule(rule, task.payload, data)
        target = task.payload if field.startswith("request.") else data
        path = field.removeprefix("request.").removeprefix("response.")
        found, actual = find_value(target, path)
        evidence = redact({field: {"expected": rule.get("value"), "actual": actual, "found": found}})
        result["checks"].append(dict(field=field, op=op, passed=passed, evidence=evidence[field]))
        if not passed:
            detail = "字段不存在"
            if found:
                detail = f"实际类型 {type(actual).__name__}"
                if field in ("result", "response.result") and type(actual) in (int, float, bool, str):
                    detail += f"，实际值 {actual!r}"
            expected = redact({field: rule.get("value")})[field]
            if op != "not_empty" and not isinstance(expected, (dict, list)):
                detail += f"，期望 {expected!r}"
            reasons.append(f"{field} {op} 断言失败（{detail}）")
        if field in ("result", "response.result") and op == "==":
            has_expected_result = True
    if reasons:
        return dict(result, status="FAIL", reason="；".join(reasons))
    if generic:
        if not any(not r["field"].startswith("request.") and r["op"] == "==" for r in case["assertions"]):
            return dict(result, status="UNVERIFIED", reason="缺少明确的响应相等断言")
    elif not has_expected_result:
        return dict(result, status="UNVERIFIED", reason="缺少明确的 result 相等断言")
    return dict(result, status="PASS")


def run_case(executor, case):
    validate_rules(case["assertions"])
    request = case["request"]
    try:
        executor.connect()
        executor.subscribe(request["response_topic"])
        task = executor.publish(**request, match=case["match"], timeout=case["timeout"],
                                final_match=case.get("final_match"))
        executor.wait_response(task)
        result = verdict(case, task)
    except TransportError as exc:
        result = dict(status="ERROR", business="UNKNOWN", reason=str(exc), checks=[])
    return dict(result, request=request, name=case["name"])
