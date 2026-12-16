import pytest
import yaml

from gateway.config_loader import ROOT, load_config


@pytest.mark.parametrize("field,value", [
    ("qos", True), ("qos", 3), ("port", 65536), ("tls", "false"), ("host", " "),
    ("subscribe_timeout_seconds", 0), ("publish_timeout_seconds", float("inf")),
])
def test_invalid_settings(settings, tmp_path, field, value):
    settings[field] = value
    data = dict(gateway={"usbmac": "4851FFFFFF01"}, mqtt=settings, response_timeout_seconds=3)
    path = tmp_path / "local.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf8")
    with pytest.raises(ValueError):
        load_config(path)


def test_missing_host(monkeypatch):
    monkeypatch.delenv("MQTT_HOST", raising=False)
    with pytest.raises(ValueError, match="MQTT_HOST"):
        load_config(ROOT / "config/gateway.example.yaml")


def test_normalize_config(settings, tmp_path):
    data = dict(gateway={"usbmac": "48:51:ff:ff:ff:01"}, mqtt=settings, response_timeout_seconds=3)
    path = tmp_path / "local.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf8")
    assert load_config(path)["gateway"]["usbmac"] == "4851FFFFFF01"
