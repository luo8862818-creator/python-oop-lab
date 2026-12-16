import math
from pathlib import Path

import yaml

from bedband.config_loader import _expand
from bedband.protocol.mac_utils import normalize_mac

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "config/gateway.yaml"


def positive(value, name):
    if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} 必须是正数")
    return value


def load_config(path=DEFAULT):
    try:
        config = _expand(yaml.safe_load(Path(path).read_text(encoding="utf8")))
    except yaml.YAMLError:
        raise ValueError("网关 YAML 格式错误") from None
    if not isinstance(config, dict) or not isinstance(config.get("gateway"), dict):
        raise ValueError("缺少 gateway 配置")
    gateway = config["gateway"]
    gateway["usbmac"] = normalize_mac(gateway.get("usbmac"))
    m = config.get("mqtt")
    if not isinstance(m, dict) or not all(isinstance(m.get(k), str)
                                          for k in ("host", "username", "password")):
        raise ValueError("mqtt.host、username、password 必须为字符串")
    if not m["host"].strip() or type(m.get("tls")) is not bool:
        raise ValueError("mqtt.host 或 tls 无效")
    for key, low, high in (("port", 1, 65535), ("keepalive", 1, 65535), ("qos", 0, 2)):
        if type(m.get(key)) is not int or not low <= m[key] <= high:
            raise ValueError(f"mqtt.{key} 无效")
    for key in ("connect_timeout_seconds", "subscribe_timeout_seconds", "publish_timeout_seconds"):
        positive(m.get(key), key)
    positive(config.get("response_timeout_seconds"), "response_timeout_seconds")
    return config
