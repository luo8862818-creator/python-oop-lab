"""合成上行包经 Collector、任务校验和报告渲染，全程离线。"""

import json

import pytest

from bedband.config_loader import EXAMPLE, load_config, sleep_only
from bedband.mqtt.message_collector import Collector
from bedband.report.html_report import render_html
from bedband.report.report_generator import console_text
from bedband.validators.gateway import evaluate
from conftest import packet


MAC = "02ABCDEF0001"
OTHER_MAC = "02ABCDEF0002"
TASK = "00000000-0000-4000-8000-000000000001"
OTHER_TASK = "00000000-0000-4000-8000-000000000002"

# 沿用 gateway_v16.json 前三条数据的 E3 头和长度，载荷全部合成。
START = "e3051166200000"
DATA_0 = "e320116b400000" + "00" * 27
DATA_1 = "e344116b400001" + "00" * 63
DATA_2 = "e3bf1168300002" + "00" * 186
END = "e305116c500003"


@pytest.mark.parametrize("count,expected", [("0001", "PASS"), ("0002", "FAIL")])
def test_sm02_history_variant(count, expected):
    from bedband.validators.sleep_history import validate_history
    frames = [START, "e339116b410000" + "00" * 52, "e305116c51" + count]
    assert validate_history([{"item": {"syncData": frames}}])["status"] == expected


def offline_config(**options):
    c = load_config(EXAMPLE)
    sleep_only(c, **options)
    c["devices"]["include"] = [MAC]
    c["report"].update(save_raw_mqtt=False, save_parsed_data=False, save_failure_details=False)
    return c


@pytest.fixture
def config():
    return offline_config()


def packets(config, mac=MAC, task=TASK):
    return [
        packet(config, 1, False, mac=mac, taskId=task,
               syncData=[START, DATA_0, DATA_1], syncDataCnt=3),
        packet(config, 2, True, mac=mac, taskId=task,
               syncData=[DATA_2, END], syncDataCnt=2),
    ]


def missing_one(config):
    first, last = packets(config)
    first["syncData"].remove(DATA_1)
    first["syncDataCnt"] = 2
    return [first, last]


def collect(config, messages):
    collector = Collector(config)
    collector.started_at = 0
    topic = next(t for t, name in collector.channels.items() if name == "sleep_sync")
    for at, message in enumerate(messages):
        collector.receive(topic, json.dumps(message), at=at)
    return collector


def test_complete_history(config):
    result = evaluate(collect(config, packets(config)), now=10)
    sync = result["devices"][MAC]["sleep_sync"]
    task, = sync["tasks"]
    assert result["status"] == sync["status"] == task["status"] == "PASS"
    assert task["mqtt_status"] == task["history"]["status"] == "PASS"
    assert task["arrival"] == [1, 2] and task["items"] == 5
    assert task["history"]["expected"] == task["history"]["actual"] == 3
    assert sync["missing_frames"] == 0
    html = render_html(result)
    assert "MQTT 包校验" in html and "历史帧校验" in html and "期望 3 条，实际 3 条" in html
    assert sync["completed"] == 1 and not result["failures"]


def test_intact_mqtt_missing_history_frame(config):
    collector = collect(config, missing_one(config))
    result = evaluate(collector, now=10)
    device = result["devices"][MAC]
    sync = device["sleep_sync"]
    task, = sync["tasks"]
    assert task["mqtt_status"] == "PASS"
    assert task["arrival"] == [1, 2] and task["missing"] == []
    assert task["end_positions"] == [2] and task["last_result"] == "complete"
    history = task["history"]
    assert history["missing"] == ["0001"]
    assert sync["missing_count"] == 0 and sync["missing_frames"] == 1
    assert (history["expected"], history["actual"]) == (3, 2)
    assert history["status"] == task["status"] == sync["status"] == "FAIL"
    assert sync["completed"] == 0 and device["status"] == result["status"] == "FAIL"
    summary = "MQTT PASS，历史帧 FAIL，缺失 0001，期望 3 条，实际 2 条"
    html = render_html(result)
    assert 'data-title="缺包">0</td>' in html and 'data-title="缺帧">1</td>' in html
    for report in (console_text(result), html):
        assert any(MAC in line and f"taskId={TASK}" in line and summary in line
                   for line in report.splitlines())
    assert evaluate(collector, now=10) == result


def test_disabled_in_yaml(tmp_path):
    path = tmp_path / "disabled.yaml"
    path.write_text("sleep_sync_assertions:\n  history_frames:\n    enabled: false\n", encoding="utf-8")
    c = offline_config(history_path=path)
    result = evaluate(collect(c, missing_one(c)), now=10)
    task, = result["devices"][MAC]["sleep_sync"]["tasks"]
    assert task["history"]["status"] == "DISABLED"
    assert result["devices"][MAC]["sleep_sync"]["missing_frames"] is None
    assert task["mqtt_status"] == task["status"] == result["status"] == "PASS"


def test_invalid_switch_rejected_before_capture(tmp_path):
    path = tmp_path / "invalid.yaml"
    path.write_text('sleep_sync_assertions:\n  history_frames:\n    enabled: "false"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="history_frames.enabled"):
        offline_config(history_path=path)


def test_no_history_diagnosis_for_failed_connection(config):
    failed = packet(config, mac=MAC, taskId=TASK, connResult=0, syncData=[], syncDataCnt=0)
    result = evaluate(collect(config, [failed]), now=10)
    task, = result["devices"][MAC]["sleep_sync"]["tasks"]
    assert task["mqtt_status"] == task["status"] == "FAIL"
    assert task["history"]["status"] == "UNVERIFIED"
    assert len(task["errors"]) == 1 and "连接失败" in task["errors"][0]


def test_legacy_report_without_history(config):
    result = evaluate(collect(config, packets(config)), now=10)
    sync = result["devices"][MAC]["sleep_sync"]
    task, = sync["tasks"]
    del sync["missing_frames"], task["mqtt_status"], task["history"]
    html = render_html(result)
    assert TASK in html and "历史帧校验" not in html and 'data-title="缺帧">—</td>' in html


@pytest.mark.parametrize("changes", [
    {"pkgSeq": 3}, {"syncDataCnt": 1}, {"isEnd": False, "syncResult": "normal"},
    {"syncResult": "normal"},
])
def test_bad_mqtt_with_complete_history(config, changes):
    first, last = packets(config)
    last.update(changes)
    result = evaluate(collect(config, [first, last]), now=10)
    task, = result["devices"][MAC]["sleep_sync"]["tasks"]
    assert task["history"]["status"] == "PASS"
    assert task["mqtt_status"] == task["status"] == result["status"] == "FAIL"


@pytest.mark.parametrize("data, reason", [
    ([DATA_0, DATA_1, DATA_1, END], "重复 0001"),
    ([DATA_0, DATA_2, DATA_1, END], "乱序"),
    ([DATA_0, DATA_1, DATA_2, "e305116c500002"], "期望 2 条，实际 3 条"),
    ([DATA_0, DATA_1, DATA_2, "e305116c500004"], "期望 4 条，实际 3 条"),
    ([DATA_0, DATA_1, DATA_2, "e30511ff400003"], "未识别"),
])
def test_history_checks_independent_of_packet_counts(config, data, reason):
    first, last = packets(config)
    first["syncData"][1:] = data[:2]
    last["syncData"] = data[2:]
    result = evaluate(collect(config, [first, last]), now=10)
    task, = result["devices"][MAC]["sleep_sync"]["tasks"]
    assert task["mqtt_status"] == "PASS" and task["status"] == "FAIL"
    assert reason in " ".join(task["history"]["errors"])


def test_interleaved_tasks_isolated_by_normalized_mac_and_task_id(config):
    config["devices"]["include"].append(OTHER_MAC)
    a, b = missing_one(config)
    b["mac"] = "02:ab:cd:ef:00:01"
    c, d = packets(config, task=OTHER_TASK)
    e, f = packets(config, mac=OTHER_MAC)
    result = evaluate(collect(config, [a, c, e, d, b, f]), now=10)
    devices = result["devices"]
    assert {(t["mac"], t["taskId"]): t["status"]
            for device in devices.values() for t in device["sleep_sync"]["tasks"]} == {
        (MAC, TASK): "FAIL", (MAC, OTHER_TASK): "PASS", (OTHER_MAC, TASK): "PASS",
    }
    assert devices[MAC]["sleep_sync"]["completed"] == 1
    assert devices[MAC]["status"] == "FAIL" and devices[OTHER_MAC]["status"] == "PASS"
