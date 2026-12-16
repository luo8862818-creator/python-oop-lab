"""独立于用户用例的 YAML 引擎回归，负向测试需要确认框架确实判错。"""
import json
from uuid import UUID

import pytest

from gateway.yaml_cases import build_case, read_yaml, load_cases
from gateway.yaml_runner import check_rule, run_case, validate_rules


@pytest.fixture
def config():
    return dict(usbmac="4851FFFFFF01", templates={"get": dict(
        topic="down/${usbmac}", response_topic="up/${usbmac}", timeout=1,
        payload=dict(taskId="${taskId}", usbmac="${usbmac}", action="get",
                     options={"keep": 1, "drop": 2}), match=["taskId", "usbmac"])})


def row(**kwargs):
    data = dict(id="T1", name="模拟查询", template="get", mock="success",
                assertions=[dict(field="result", op="==", value=1)])
    return dict(data, **kwargs)


@pytest.mark.parametrize("value", [False, None, "123", 123, 1.5, [], [1, "2"], {"x": False}])
def test_preserves_wire_type(config, executor, client, value):
    case = build_case(row(override={"options.keep": value}, delete=["options.drop"]), config)
    client.reply = lambda wire: client.receive(dict(wire, result=1), case["request"]["response_topic"])
    assert run_case(executor, case)["status"] == "PASS"
    sent = json.loads(client.sent[0][1])
    assert sent["options"] == {"keep": value}
    assert type(sent["options"]["keep"]) is type(value)
    assert config["templates"]["get"]["payload"]["options"] == {"keep": 1, "drop": 2}
    assert UUID(sent["taskId"]).version == 4
    assert sent["taskId"] != build_case(row(), config)["match"]["taskId"]


@pytest.mark.parametrize("code", [True, 1.0, "1", 0, 2, None])
def test_invalid_result_fails(config, client, executor, code):
    case = build_case(row(), config)
    client.reply = lambda wire: client.receive(dict(wire, result=code), case["request"]["response_topic"])
    result = run_case(executor, case)
    assert result["status"] == "FAIL" and "result" in result["reason"]


def test_missing_expected_result(config, client, executor):
    case = build_case(row(assertions=[dict(field="action", op="not_empty")]), config)
    client.reply = lambda wire: client.receive(dict(wire, result=1), case["request"]["response_topic"])
    assert run_case(executor, case)["status"] == "UNVERIFIED"


def test_silence_timeout(config, executor, client):
    case = build_case(row(timeout=0.4, mock="silence"), config)
    assert run_case(executor, case)["status"] == "TIMEOUT"
    assert client.now == 0.4


@pytest.mark.parametrize("field,op,value,ok", [
    ("missing", "exists", False, True), ("missing", "==", None, False),
    ("items", "contains", 1, False), ("items", "length", 2, True),
    ("items", "==", [1, 2], False), ("items", "!=", [True, 2], False),
    ("x.y", ">", 2, True), ("response.x.y", "<", 3, False),
    ("x.y", "type", "int", True), ("request.action", "type", "null", True),
])
def test_rules(field, op, value, ok):
    rule = dict(field=field, op=op, value=value)
    validate_rules([rule])
    assert check_rule(rule, {"action": None}, {"items": [True, 2], "x": {"y": 3}}) is ok


@pytest.mark.parametrize("rules", [[], [{"field": "result", "op": "="}],
    [{"field": "a", "op": "exists", "value": "false"}],
    [{"field": "a", "op": "=="}], [{"field": "a", "op": "type", "value": "integer"}]])
def test_bad_rule_before_connect(config, executor, rules):
    with pytest.raises(ValueError):
        run_case(executor, build_case(row(assertions=rules), config))
    assert executor.client is None


@pytest.mark.parametrize("patch", [
    {"delete": ["action"], "override": {"action": 123}}, {"delete": ["actoin"]},
    {"delete": ["taskId"]}, {"timeout": False}, {"overide": {}}, {"match": []},
    {"template": "bad"}, {"override": {"x": "${unknown}"}},
])
def test_bad_case(config, patch):
    with pytest.raises((ValueError, AssertionError)):
        build_case(row(**patch), config)


def test_repeated_yaml_key(tmp_path):
    path = tmp_path / "case.yaml"
    path.write_text("id: one\nid: two", encoding="utf8")
    with pytest.raises(ValueError, match="重复"):
        read_yaml(path)


def test_repeated_case_id(tmp_path, config):
    (tmp_path / "config").mkdir()
    (tmp_path / "cases").mkdir()
    (tmp_path / "config/templates.yaml").write_text(json.dumps(config), encoding="utf8")
    (tmp_path / "cases/duplicate.yaml").write_text(json.dumps([row(), row()]), encoding="utf8")
    with pytest.raises(ValueError, match="重复用例 ID"):
        load_cases(tmp_path)
