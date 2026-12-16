"""从 YAML 构造独立的 MQTT 请求；模板展开不会向报文补字段。"""
import json
from copy import deepcopy
from uuid import uuid4

import yaml

from utils.variable import extract_value, replace_variables
from .config_loader import ROOT, positive


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=True)
            if not isinstance(key, str) or not key or key in result:
                raise ValueError(f"第 {key_node.start_mark.line + 1} 行字段名非字符串、为空或重复")
            result[key] = self.construct_object(value_node, deep=True)
        return result


def read_yaml(path):
    try:
        return yaml.load(path.read_text(encoding="utf-8-sig"), Loader=Loader)
    except (yaml.YAMLError, ValueError) as exc:
        raise ValueError(f"{path.name} 读取失败：{exc}") from exc


def check_keys(obj, required, optional=()):
    if not isinstance(obj, dict):
        raise ValueError("需要 YAML 映射")
    missing = set(required) - obj.keys()
    extra = obj.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValueError(f"缺少字段 {sorted(missing)}，未知字段 {sorted(extra)}")


def paths(values, name):
    if not isinstance(values, list) or not all(isinstance(k, str) and k.strip() for k in values):
        raise ValueError(f"{name} 需要字段名列表")
    return values


def change(payload, path, value=None, *, remove=False):
    parts = path.split(".")
    if not all(parts):
        raise ValueError("字段路径不能为空")
    parent = payload
    for key in parts[:-1]:
        if not isinstance(parent.get(key), dict):
            raise ValueError(f"{path} 的父字段不存在或不是对象")
        parent = parent[key]
    if remove:
        if parts[-1] not in parent:
            raise ValueError(f"无法删除不存在的字段 {path}")
        del parent[parts[-1]]
    else:
        parent[parts[-1]] = value


def build_case(case, config):
    check_keys(case, ("id", "name", "template", "assertions"),
               ("override", "delete", "match", "timeout", "mock", "final_match"))
    for key in ("id", "name", "template"):
        if not isinstance(case[key], str) or not case[key].strip():
            raise ValueError(f"{key} 需要非空字符串")
    mock = case.get("mock", "success")
    if not isinstance(mock, dict) and mock not in ("success", "rejected", "silence"):
        raise ValueError("mock 需要模拟响应映射或 success、rejected、silence")
    template = config["templates"].get(case["template"])
    if template is None:
        raise ValueError(f"未知模板 {case['template']}")
    variables = dict(usbmac=config["usbmac"], taskId=str(uuid4()))
    if config.get("mac"):
        variables["mac"] = config["mac"]
    command = build_command(template, case, variables)
    final = case.get("final_match", {})
    if not isinstance(final, dict):
        raise ValueError("final_match 需要字段映射")
    return dict(id=case["id"], name=case["name"], mock=replace_variables(mock, variables),
                generic=case["template"] not in ("config_get", "get"),
                final_match=replace_variables(final, variables), **command,
                usbmac=config["usbmac"], assertions=replace_variables(case["assertions"], variables))


def build_command(template, case, variables):
    check_keys(template, ("topic", "response_topic", "payload", "timeout", "match"))
    # 只展开字符串占位符，YAML 原生数值、列表、null 等保持原类型。
    payload = deepcopy(template["payload"])
    override = case.get("override", {})
    delete = paths(case.get("delete", []), "delete")
    if not isinstance(payload, dict) or not isinstance(override, dict):
        raise ValueError("payload 和 override 必须为映射")
    if set(delete).intersection(override):
        raise ValueError("同一个字段不能同时覆盖和删除")
    for path, value in deepcopy(override).items():
        change(payload, path, value)
    for path in delete:
        change(payload, path, remove=True)
    payload = replace_variables(payload, variables)
    json.dumps(payload, allow_nan=False)
    fields = paths(case.get("match", template["match"]), "match")
    if not fields:
        raise ValueError("match 至少需要一个关联字段")
    match = {k: extract_value(payload, k) for k in fields}
    for key in ("topic", "response_topic"):
        if not isinstance(template[key], str) or not template[key].strip():
            raise ValueError(f"{key} 必须为非空字符串")
    request = dict(topic=replace_variables(template["topic"], variables),
                   response_topic=replace_variables(template["response_topic"], variables),
                   payload=payload)
    if isinstance(payload.get("taskId"), str):
        variables["taskId"] = payload["taskId"]
    return dict(request=request, timeout=positive(case.get("timeout", template["timeout"]), "timeout"),
                match=match)


def case_rows(root=ROOT):
    cases = {}
    for path in sorted((root / "cases").glob("*.yaml")):
        rows = read_yaml(path)
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"{path.name} 需要非空用例列表")
        for index, row in enumerate(rows, 1):
            try:
                check_keys(row, ("id", "name", "template", "assertions"),
                           ("mock", "override", "delete", "match", "timeout", "final_match"))
                if row["id"] in cases:
                    raise ValueError(f"重复用例 ID {row['id']}")
                cases[row["id"]] = row
            except (AssertionError, TypeError, ValueError) as exc:
                raise ValueError(f"{path.name} 第 {index} 条用例：{exc}") from exc
    if not cases:
        raise ValueError("gateway/cases 下没有 YAML 用例")
    return cases


def load_cases(root=ROOT):
    config = read_yaml(root / "config/templates.yaml")
    check_keys(config, ("usbmac", "templates"), ("mac",))
    if not isinstance(config["usbmac"], str) or not isinstance(config["templates"], dict):
        raise ValueError("usbmac 需要字符串，templates 需要映射")
    return [build_case(row, config) for row in case_rows(root).values()]
