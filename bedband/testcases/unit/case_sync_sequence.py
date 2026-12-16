import pytest

from bedband.validators.sync_validator import validate_task, validate_sync
from conftest import packet


def run(c, packets, now=10):
    p = packets[0]
    rows = [dict(received_at=i, item=x) for i, x in enumerate(packets)]
    return validate_task(p["mac"], p["taskId"], rows, c, now)


@pytest.mark.parametrize("seqs,missing,dup,back", [
    ([1], [], [], []), ([1, 2, 3], [], [], []),
    ([1, 3, 4], [2], [], []), ([1, 2, 2, 3], [], [2], []),
    ([1, 3, 2, 4], [], [], [(3, 2)]), ([3], [1, 2], [], [])])
def test_arrival(config, seqs, missing, dup, back):
    result = run(config, [packet(config, n, i == len(seqs)-1) for i, n in enumerate(seqs)])
    assert result["arrival"] == seqs
    assert result["status"] == ("FAIL" if missing or dup or back else "PASS")
    assert (result["missing"], result["duplicates"], result["backwards"]) == (missing, dup, back)


def test_protocol(config, samples):
    assert run(config, samples["sync"])["status"] == "FAIL"
    config["gateway"]["usbmac"] = samples["sync"][0]["usbmac"]
    task = run(config, samples["sync"])
    assert task["status"] == "PASS" and task["items"] == 25
    failed = run(config, [samples["failed"]])
    assert len(failed["errors"]) == 1 and "连接失败" in failed["errors"][0]


@pytest.mark.parametrize("changes", [
    {"pkgSeq": True}, {"pkgSeq": "1"}, {"isEnd": 1}, {"taskId": "abc"}, {"taskId": None},
    {"mac": "aabbccddeeff"}, {"usbmac": "aabbccddeeff"}, {"connResult": False},
    {"dataType": "other"}, {"syncDataCnt": 4}, {"syncDataCnt": True},
    {"syncData": ["3x"]}, {"syncData": ["abc"]}, {"syncData": "12"},
    {"syncData": [], "syncDataCnt": 0}, {"syncResult": "ble_interrupt"},
    {"syncResult": "rtc_error"}, {"syncResult": "sync_error"}, {"syncResult": "normal"}])
def test_invalid(config, changes):
    config["sleep_sync_assertions"]["sync_data"]["allow_empty_packet"] = False
    assert run(config, [packet(config), {**packet(config, 2), **changes}])["status"] == "FAIL"
    assert run(config, [packet(config, end=False), {**packet(config, 2), **changes}])["status"] == "FAIL"


def test_empty_final_packet(config):
    empty = dict(syncData=[], syncDataCnt=0)
    assert run(config, [packet(config, **empty)])["status"] == "FAIL"
    assert run(config, [packet(config, end=False), packet(config, 2, **empty)])["status"] == "PASS"


def test_mismatched_valid_task_id(config):
    assert "taskId 不一致" in str(run(config, [packet(config, end=False),
        packet(config, 2, taskId="dfcaac3e-66a7-47b5-8361-5e95b4eb8857")])["errors"])


def test_end(config):
    p = packet(config)
    del p["isEnd"]
    assert "isEnd 必须" in str(run(config, [p])["errors"])
    assert "出现 2 次" in str(run(config, [packet(config), packet(config, 2)])["errors"])
    bad = run(config, [packet(config), packet(config, 2, False)])
    assert "结束后" in str(bad["errors"]) and "未出现在最后" in str(bad["errors"])
    assert "超时" in str(run(config, [packet(config, end=False)], 121)["errors"])
    config["sleep_sync_assertions"]["is_end"]["enabled"] = False
    assert run(config, [packet(config, end=False)])["status"] == "UNVERIFIED"


def test_custom_rules(config):
    config["sleep_sync_assertions"]["pkg_seq"]["expected_start"] = 0
    assert run(config, [packet(config, 0)])["status"] == "PASS"
    r = validate_sync("unused", [], config, 0)
    assert r["status"] == "FAIL"
