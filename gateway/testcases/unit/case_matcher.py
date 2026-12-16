import pytest


@pytest.mark.parametrize("data,topic,retain,kind", [
    ({"taskId": "wrong"}, "up", False, "UNMATCHED"),
    ({"taskId": "a"}, "else", False, "UNMATCHED"),
    ({}, "up", False, "INVALID_FIELD"),
    ({"taskId": 1}, "up", False, "INVALID_FIELD"),
    (b"not json", "up", False, "MALFORMED"),
    ({"taskId": "a"}, "up", True, "RETAINED"),
])
def test_ignore_unrelated_messages(ready, send, client, data, topic, retain, kind):
    task = send()
    client.receive(data, topic, retain)
    ready.wait_response(task)
    assert not task.responses and task.status == "TIMEOUT"
    assert ready.events[0]["kind"] == kind


def test_late_and_duplicate(ready, send, client):
    first = send()
    ready.wait_response(first)
    second, third = send("b"), send("c")
    for key in ("a", "b", "b", "c"):
        client.receive({"taskId": key})
    ready.wait_response(third)
    assert [e["kind"] for e in ready.events] == ["LATE", "MATCHED", "DUPLICATE", "MATCHED"]
    assert len(second.responses) == 1 and first.final is None


def test_same_id_ambiguous(ready, send, client):
    a, b = send(), send()
    client.receive({"taskId": "a"})
    ready.wait_response(a)
    assert a.internal_id != b.internal_id
    assert a.status == b.status == "UNVERIFIED"
    assert ready.events[0]["candidates"] == [a.internal_id, b.internal_id]


def test_interleaved_progress(ready, client):
    def command(mac):
        fields = dict(taskId="same", mac=mac)
        return ready.publish("down", fields, response_topic="up", match=fields,
                             final_match={"msgType": "result"}, timeout=3)
    a, b = command("001"), command("002")
    for task, stage in [(b, "progress"), (a, "progress"), (b, "result"), (a, "result")]:
        client.receive(dict(task.payload, msgType=stage))
    ready.wait_response(a)
    assert a.final["mac"] == "001" and b.final["mac"] == "002"
    assert len(a.responses) == len(b.responses) == 2


def test_negative_command_custom_match(ready, client):
    t = ready.publish("down", {"mac": "?"}, response_topic="up", match={"target": ""}, timeout=2)
    client.receive({"target": "", "result": "0"})
    assert ready.wait_response(t)["result"] == "0"
