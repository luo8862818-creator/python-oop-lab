import pytest
import yaml

from bedband.config_loader import EXAMPLE, load_config, topics


def test_edit_yaml(tmp_path, monkeypatch):
    c = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    c["mqtt"].update(host="${MQTT_HOST}", username="${MQTT_USERNAME}", password="${MQTT_PASSWORD}")
    c["devices"]["include"].extend(["aa:bb:cc:dd:ee:ff", "123456789000", *c["devices"]["exclude"]])
    c["broadcast_assertions"]["min_messages_per_device"] = 20
    p = tmp_path / "custom.yaml"
    p.write_text(yaml.safe_dump(c), encoding="utf-8")
    for name in ("HOST", "USERNAME", "PASSWORD"):
        monkeypatch.setenv("MQTT_" + name, "example")
    c = load_config(p, live=True)
    assert c["mqtt"]["host"] == "example"
    assert len(c["devices"]["include"]) == 6
    assert c["broadcast_assertions"]["min_messages_per_device"] == 20
    assert len(topics(c)) == 3
    assert all(t.endswith(c["gateway"]["usbmac"]) for t in topics(c))


def test_missing_env(monkeypatch, tmp_path, config):
    config["mqtt"]["host"] = "${MQTT_HOST}"
    path = tmp_path / "env.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    monkeypatch.delenv("MQTT_HOST", raising=False)
    with pytest.raises(ValueError, match="MQTT_HOST"):
        load_config(path, live=True)


def test_local_mqtt_settings(tmp_path, monkeypatch, config):
    for name in ("HOST", "USERNAME", "PASSWORD"):
        monkeypatch.delenv("MQTT_" + name, raising=False)
    config["mqtt"].update(host="broker.invalid", username="test", password="sample#123")
    path = tmp_path / "bedband.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    assert load_config(path, live=True)["mqtt"] == config["mqtt"]


def test_template_has_no_credentials():
    mqtt = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))["mqtt"]
    assert all(mqtt[key] == "" for key in ("host", "username", "password"))


@pytest.mark.parametrize("key,value", [("qos", True), ("port", -1), ("tls", 0), ("topics", {})])
def test_bad_config(tmp_path, key, value):
    c = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    c["mqtt"][key] = value
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(c), encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(path)


@pytest.mark.parametrize("pattern", ["VS/DOWNLINK/{USBMAC}", "prefix/#", "prefix/{USBMAC}/+"])
def test_bad_topic(pattern, config):
    c = config
    c["mqtt"]["topics"]["sleep_sync"]["topic"] = pattern
    with pytest.raises(ValueError, match="topic"):
        topics(c)


@pytest.mark.parametrize("new,old,expected", [(None, False, False), (True, False, True), (False, True, False)])
def test_allure_setting_migration(tmp_path, new, old, expected):
    data = yaml.safe_load(EXAMPLE.read_text(encoding="utf8"))
    data["report"].pop("allure")
    data["report"]["html"] = old
    if new is not None:
        data["report"]["allure"] = new
    path = tmp_path / "legacy.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf8")
    report = load_config(path)["report"]
    assert report["allure"] is expected and "html" not in report
