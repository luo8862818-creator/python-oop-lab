import json
import pytest

from bedband.mqtt.message_collector import Collector
from bedband.validators.gateway import evaluate
from conftest import adv, algorithm, packet


def simulation(c, path, *, absent=None, no_sync=None, gap=None, serial=False):
    collector = Collector(c, path)
    topics = {k: t for t, k in collector.channels.items()}
    macs = list(collector.devices) + c["devices"]["exclude"] + ["000000000001"]
    for t, state in enumerate([2, 1]):
        for channel in ("broadcast", "connected_data"):
            items = [dict(mac=m.lower(), rssi="-62", adv=adv(m, state), data=algorithm(state))
                     for m in macs if channel != "broadcast" or m != absent]
            collector.receive(topics[channel], json.dumps(
                dict(usbmac=c["gateway"]["usbmac"], device=items)), t)
    messages = []
    for i, mac in enumerate(macs):
        if mac == no_sync:
            continue
        start = i * 10 if serial else i
        for seq in (1, 2, 3):
            if seq == 2 and gap == mac:
                continue
            p = packet(c, seq, seq == 3, mac=mac)
            if i == 1:
                p["taskId"] = "dfcaac3e-66a7-47b5-8361-5e95b4eb8857"
            messages.append((start + seq * 2, json.dumps(p)))
    for t, value in sorted(messages):
        collector.receive(topics["sleep_sync"], value, t)
    return collector


def test_independent(config, tmp_path):
    collector = simulation(config, tmp_path)
    first = next(iter(collector.devices))
    topic = next(t for t, k in collector.channels.items() if k == "sleep_sync")
    collector.receive(topic, json.dumps(packet(config, taskId="dfcaac3e-66a7-47b5-8361-5e95b4eb8857")), 20)
    r = evaluate(collector, 30)
    assert r["status"] == "PASS" and len(r["devices"]) == 4 and r["overlaps"]
    assert r["devices"][first]["sleep_sync"]["completed"] == 2
    for mac, device in r["devices"].items():
        assert mac not in config["devices"]["exclude"]
        assert device["broadcast"]["count"] == device["connected_data"]["count"] == 2
        assert device["sleep_sync"]["tasks"][0]["arrival"] == [1, 2, 3]
        assert device["lifecycle"]["status"] == "UNVERIFIED"


@pytest.mark.parametrize("problem", ["absent", "no_sync", "gap"])
def test_one_bad(config, tmp_path, problem):
    bad, *others = config["devices"]["include"]
    result = evaluate(simulation(config, tmp_path, **{problem: bad}), 50)
    assert result["status"] == "FAIL" and result["devices"][bad]["status"] == "FAIL"
    assert all(result["devices"][m]["status"] == "PASS" for m in others)
    if problem == "gap":
        assert result["devices"][bad]["sleep_sync"]["tasks"][0]["missing"] == [2]


def test_serial(config, tmp_path):
    collector = simulation(config, tmp_path, serial=True)
    r = evaluate(collector, 100)
    assert r["status"] == "PASS" and not r["overlaps"]
    config["sleep_sync_assertions"]["multi_device"]["require_overlapping_tasks"] = True
    assert evaluate(collector, 100)["status"] == "FAIL"


def test_missing_identity_isolated(config, tmp_path):
    collector = simulation(config, tmp_path)
    topic = next(t for t, k in collector.channels.items() if k == "sleep_sync")
    bad = packet(config, taskId=[], syncData=None)
    collector.receive(topic, json.dumps(bad), 20)
    result = evaluate(collector, 50)
    sync = result["devices"][bad["mac"]]["sleep_sync"]
    assert sync["completed"] == 1 and sync["status"] == "FAIL"
    assert sync["tasks"][1]["taskId"] is None


def test_nothing_received(config, tmp_path):
    result = evaluate(Collector(config, tmp_path), 50)
    assert result["status"] == "FAIL"
    assert all(d["status"] == "FAIL" for d in result["devices"].values())
