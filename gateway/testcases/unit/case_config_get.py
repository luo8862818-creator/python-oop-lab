import json
from uuid import UUID

import pytest

from gateway.protocol.config import run_get


def test_response_before_ack(executor, sample, client):
    mac = sample["usbmac"]
    def reply(request):
        assert set(request) == {"taskId", "action", "usbmac"}
        assert UUID(request["taskId"]).version == 4
        assert request["action"] == "get" and request["usbmac"] == mac
        client.receive(dict(sample, taskId=request["taskId"]), client.subs[0])
    client.reply = reply
    result = run_get(executor, mac.lower(), 2)
    assert result["status"] == "PASS"
    assert result["differences"]["sm02_filter_mask"].startswith("UNVERIFIED")
    assert client.sent[0][0] == "VS/DOWNLINK/GE/CONFIG/" + mac
    assert client.subs == ["VS/UPLINK/GE/CONFIG/RSP/" + mac]
    assert executor.tasks[0].publish_state == "ACKED" and client.closed


@pytest.mark.parametrize("patch,status,business", [
    ({"result": 0}, "FAIL", "FAILED"),
    ({"result": 2}, "FAIL", "UNKNOWN"),
    ({"result": "1"}, "FAIL", "UNKNOWN"),
    ({"result": True}, "FAIL", "UNKNOWN"),
    ({"result": 1.0}, "FAIL", "UNKNOWN"),
    ({"result": None}, "FAIL", "UNKNOWN"),
    ({}, "FAIL", "UNKNOWN"),
    ({"action": "set", "result": 1}, "FAIL", "UNKNOWN"),
    ({"result": 1, "model": 42}, "PASS", "SUCCESS"),
    ({"result": 1, "usbmac": "FFFFFFFFFFFF"}, "TIMEOUT", "UNKNOWN"),
    ({"result": 1, "taskId": "wrong"}, "TIMEOUT", "UNKNOWN"),
])
def test_get_verdict(executor, client, sample, patch, status, business):
    client.reply = lambda req: client.receive(dict(req, **patch), client.subs[0])
    result = run_get(executor, sample["usbmac"], 2)
    assert (result["status"], result["business"]) == (status, business)
    if status != "PASS":
        assert result["reason"]
    else:
        assert "WARNING" in result["differences"]["model"]


def test_no_response(executor, client, sample):
    result = run_get(executor, sample["usbmac"], 3)
    assert result["status"] == "TIMEOUT" and client.now == 3
    assert len(client.sent) == 1 and json.loads(client.sent[0][1])["action"] == "get"


def test_network_error(executor, client, sample):
    client.conn = None
    result = run_get(executor, sample["usbmac"], 3)
    assert result["status"] == "ERROR" and client.closed and not client.sent


def test_unattributed_invalid_response(executor, client, sample):
    client.reply = lambda req: client.receive({"action": "get", "result": 1}, client.subs[0])
    result = run_get(executor, sample["usbmac"], 3)
    assert result["status"] == "TIMEOUT" and "异常报文" in result["reason"]


def test_get_4g(executor, client, sample):
    client.reply = lambda req: client.receive(dict(req, result=1, model="VS-GE03-03",
                                                  filter_rssi=101), client.subs[0])
    result = run_get(executor, sample["usbmac"], 3)
    assert result["status"] == "PASS" and "wifi_server" not in result["differences"]
    assert "WARNING" in result["differences"]["filter_rssi"]
