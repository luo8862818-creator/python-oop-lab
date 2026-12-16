import re


def normalize_mac(value):
    if isinstance(value, str):
        mac = value.strip().replace(":", "").replace("-", "").upper()
        if re.fullmatch("[0-9A-F]{12}", mac):
            return mac
    raise ValueError("MAC 地址格式错误")


def target_mac(value, devices):
    mac = normalize_mac(value)
    if mac in devices["include"] and mac not in devices["exclude"]:
        return mac
    return None
