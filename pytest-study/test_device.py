def test_name(device):
    assert device["name"] == "SC02"


def test_rssi(device):
    assert device["rssi"] == -65