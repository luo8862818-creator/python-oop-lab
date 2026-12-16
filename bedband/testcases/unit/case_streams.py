import json

from bedband.mqtt.message_collector import Collector
from bedband.validators.lifecycle_validator import validate_lifecycle
from bedband.validators.stream_validator import validate_stream
from conftest import adv, algorithm


def stream(c, path, states, channel="broadcast"):
    collector = Collector(c, path)
    mac = next(iter(collector.devices))
    topic = next(t for t, k in collector.channels.items() if k == channel)
    for t, state in states:
        item = dict(mac=mac, rssi="-60", adv=adv(mac, state), data=algorithm(state))
        collector.receive(topic, json.dumps(dict(usbmac=c["gateway"]["usbmac"], device=[item])), t)
    return collector.devices[mac]


def test_gaps(config, tmp_path):
    rows = stream(config, tmp_path, [(0, 2), (2, 1), (8, 1)])["broadcast"]
    r = validate_stream("broadcast", rows, config)
    assert r["status"] == "PASS" and r["mean_gap"] == 4 and r["max_gap"] == 6
    assert r["rssi"] == [-60] * 3
    config["broadcast_assertions"]["max_receive_gap_seconds"] = 5
    assert validate_stream("broadcast", rows, config)["status"] == "FAIL"


def test_lifecycle(config, tmp_path):
    rows = stream(config, tmp_path, [(0, 1), (2, 3), (4, 1), (33, 1), (34, 15), (38, 15)])
    r = validate_lifecycle(rows, config, 55)
    ep, = r["episodes"]
    assert r["first_leave_at"] == 0 and ep["continuous_leave_at"] == 4
    assert ep["due_at"] == ep["notice_at"] == 34 and ep["broadcast_stopped"]
    assert ep["further_sleep"] == r["status"] == "UNVERIFIED"
    assert validate_lifecycle(rows, config, 39)["episodes"][0]["broadcast_stopped"] is None
    assert validate_lifecycle(rows, config, 55, [{"received_at": 40}])["episodes"][0]["broadcast_stopped"] is None


def test_connected(config, tmp_path):
    rows = stream(config, tmp_path, [(0, 1), (20, 15)], "connected_data")
    assert validate_stream("connected_data", rows["connected_data"], config)["status"] == "PASS"
    r = validate_lifecycle(rows, config, 70)
    assert r["connected_notice_seen"] and r["episodes"][0]["ble_disconnected"] is None
    config["sleep_lifecycle_assertions"]["timing_mode"] = "strict"
    assert validate_lifecycle(rows, config, 70)["status"] == "FAIL"


def test_no_evidence(config, tmp_path):
    rows = stream(config, tmp_path, [(0, 1)])
    assert validate_lifecycle(rows, config, 100)["episodes"][0]["threshold_reached_at"] is None
    rows = stream(config, tmp_path, [(0, 1), (50, 1)])
    config["sleep_lifecycle_assertions"]["timing_mode"] = "strict"
    assert validate_lifecycle(rows, config, 100)["status"] == "FAIL"
    config["sleep_lifecycle_assertions"]["max_observation_gap_seconds"] = 3
    assert validate_lifecycle(rows, config, 100)["status"] == "UNVERIFIED"
