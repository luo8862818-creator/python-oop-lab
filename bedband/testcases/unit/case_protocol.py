import pytest

from bedband.protocol.broadcast_parser import parse_broadcast
from bedband.protocol.connected_data_parser import parse_connected
from bedband.protocol.sync_data_parser import packet_errors
from conftest import adv, algorithm


@pytest.mark.parametrize("code,name", [(0, "未知"), (1, "无人"), (2, "安静在位"), (3, "体动"),
                                       (4, "重物"), (5, "保留"), (15, "休眠通知")])
def test_adv(code, name):
    d = parse_broadcast(adv("11223344", code))
    assert (d["presence"], d["presence_name"], d["product"]) == (code, name, 4)
    assert d["sleep_stage"] == 3 and d["time_synced"]
    assert d["mac_suffix"] == "11223344" and d["timezone_minutes"] == -60
    assert d["hrv_quality"] == 85 and d["systolic"] == 120


def test_scan_storage():
    d = parse_broadcast("020106", adv("00000000", status=1)[6:])
    assert d["source"] == "scan" and d["voltage_mv"] == 2850 and "hrv_quality" not in d


@pytest.mark.parametrize("payload,raw,state", [
    ("031a0600002c20166440364a0effb432ff", "0x40", 0),
    ("031a040000862016644137480dff6d44ff", "0x41", 1),
    ("031a040000862016644f28480eff6d44ff", "0x4F", 15),
])
def test_captured_presence(payload, raw, state):
    parsed = parse_broadcast("0201060509534d303215ff565301" + payload)
    assert (parsed["presence_byte"], parsed["presence"]) == (raw, state)


@pytest.mark.parametrize("part", ["FE56530103", "FF53560103", "FF56530203", "FF56530104"])
def test_wrong_header(part):
    with pytest.raises(ValueError):
        parse_broadcast(adv("12345678").replace("FF56530103", part))


def test_format(samples):
    frame = adv("12345678")
    for invalid in ["", "xy", frame[:-2], frame[:-1], samples["other_adv"]["adv"]]:
        with pytest.raises(ValueError):
            parse_broadcast(invalid)
    with pytest.raises(ValueError):
        parse_broadcast(frame[:32], frame[32:])
    d = parse_broadcast(frame[:-12] + "fffffffffeff")
    assert d["validity"]["hr"] == "无效"
    assert d["validity"]["diastolic"] == "无血压功能"


def test_algorithm():
    d, other = parse_connected(algorithm() + "fa01ff")
    assert d["temperature"] == -3 and d["activity"] == 3 and d["sleep_stage"] == 4
    assert d["diastolic"] == 80 and d["systolic"] == 120
    assert d["ahi"]["byte_order"] == "待确认" and other["unknown"]
    d, = parse_connected(algorithm().replace("fd50", "6450"), "big")
    assert d["validity"]["temperature"] == "传感器异常"
    assert d["ahi"]["duration_s"] == 18 and d["ahi"]["parameter_value"] == 880


@pytest.mark.parametrize("bad", ["0", "06", "060100", "zz", "04020102", algorithm()[:-2]])
def test_short(bad):
    with pytest.raises(ValueError):
        parse_connected(bad)


def test_gateway_samples(samples, config):
    d, = parse_connected(samples["connected"]["device"][0]["data"])
    assert d["type"] == 4 and d["seq"] == 0x60 and len(d["samples"]) == 25
    rules = config["sleep_sync_assertions"]
    for p in samples["sync"]:
        assert packet_errors(p, rules) == []
    assert len(packet_errors(samples["failed"], rules)) == 1


def test_passive_responses_and_sensor_frames():
    info, battery, accel, file_response = parse_connected(
        "e2060101640fa000" "0303500e10" "020801fafffe00030004" "e3051166200000")
    assert info["device_info"]["voltage_mv"] == 4000
    assert battery["voltage_mv"] == 3600
    assert accel["temperature"] == -6 and accel["xyz"] == [(-2, 3, 4)]
    assert file_response["response_hex"] == "1166200000"
