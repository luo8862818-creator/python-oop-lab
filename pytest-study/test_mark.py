import pytest


@pytest.mark.smoke
def test_login():
    assert True

@pytest.mark.smoke
@pytest.mark.mqtt
def test_mqtt_connect():
    assert True


@pytest.mark.mqtt
def test_mqtt_send():
    assert True


@pytest.mark.http
def test_http_request():
    assert True

device_online = True


@pytest.mark.skipif(
    not device_online,
    reason="设备不在线"
)
def test_device():
    assert True


@pytest.mark.xfail(reason="已知缺陷，等待研发修复")
def test_add():
    assert 2 + 3 == 6