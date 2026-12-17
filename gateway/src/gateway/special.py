"""专项菜单。预检不创建会话，每次只授权一个场景。"""
from copy import deepcopy
from time import time
from urllib.parse import urlsplit

from bedband.protocol.mac_utils import normalize_mac
from bedband.report.allure_report import serve

from .config_loader import ROOT, load_config, positive
from .console import Console, emit
from .config_set import CheckFailed
from .mqtt.executor import TransportError
from .mqtt.session import MqttSession, WindowClosed
from .protocol.ota import prepare, scenarios
from .report.report_generator import write_report
from .special_ble import run_ble, sleep_rules
from .special_config import run_config
from .special_ota import run_upgrade

CASES = {
    "O01": "同一设备传输中重复升级", "O02": "A 传输中升级另一台 SM02 B",
    "O03a": "不存在设备失败后升级 A", "O03b": "不存在设备失败后升级 SC02",
    "O04": "下载中断 Wi-Fi 后重试（人工断网）", "O05": "传输中断电后重试（人工断电）",
    "O06": "下载地址无效后重试", "O07": "传输中连接或断开（选一项）",
    "O08": "传输中复用 taskId", "O09": "错包测试！向 SM02 下发 SC02 包（专用机）",
    "O10": "缺失字段，含嵌套 mac 和 taskId（10 条）",
    "O11": "下载完成切换 Broker（人工切换）", "O12": "同名包缓存（人工替换）",
    "O13": "连续 3 次下载失败后升级",
    "C01": "扫描周期 0", "C02": "扫描周期 -1", "C03": "扫描周期字符串 abc",
    "C04": "MQTT 端口 65536（人工设置）", "C05": "合法与非法字段混合",
    "C06": "连续 SET 三次", "C07": "SET 后立即断电（人工断电）",
    "C08": "MQTT 不可达（人工设置）",
    "B01": "连续连接 10 次，断开再连接", "B02": "连接不存在设备后立即连接 A",
    "B03": "同步中断开并重试", "B04": "同步中重复请求", "B05": "同步中断网并重试（人工断网）",
    "B06": "顺序同步 A、B 后观察广播", "B07": "同时请求 A、B，检查交叠",
}

BASE = {"O01": "005", "O03b": "009", "O05": "008", "O06": "007", "O08": "004",
        "O10": "003"}
RISK = {"O04", "O05", "O09", "O11", "C04", "C07", "C08", "B05"}


def address(value, label):
    try:
        return normalize_mac(value)
    except ValueError:
        raise ValueError(f"请填写 {label} 的 12 位 MAC") from None


def plan(key, cfg):
    if key not in CASES:
        raise ValueError("未知专项")
    ota = cfg.get("ota", {})
    sm, sc = ota.get("SM02", {}), ota.get("SC02", {})
    usb = cfg["gateway"]["usbmac"]
    p = dict(key=key, usb=usb, timeout=cfg["response_timeout_seconds"])
    if key.startswith("C"):
        return p
    a = address(sm.get("mac"), "ota.SM02.mac") if key.startswith("O") else address(
        cfg["gateway"].get("mac"), "gateway.mac")
    p["a"] = a
    if a == usb:
        raise ValueError("外设不能是网关本身")
    if key == "O07" and address(cfg["gateway"].get("mac"), "gateway.mac") != a:
        raise ValueError("gateway.mac 须与 ota.SM02.mac 一致")
    if key in ("O02", "B06", "B07"):
        p["b"] = address(sm.get("second_mac"), "ota.SM02.second_mac")
        others = [sm.get("mac"), sc.get("mac"), *sc.get("macs", [])]
        if p["b"] in {usb, a, *(normalize_mac(v) for v in others if v)}:
            raise ValueError("B 必须是另一台 SM02")
    if key in ("O03a", "O03b", "B02"):
        p["absent"] = address(ota.get("absent_mac"), "ota.absent_mac")
        known = [sm.get("mac"), sm.get("second_mac"), sc.get("mac"), cfg["gateway"].get("mac"),
                 *sc.get("macs", []), *cfg.get("effects", {}).values()]
        if p["absent"] in {usb, a, *(normalize_mac(v) for v in known if v)}:
            raise ValueError("不存在地址与现场设备冲突")
    if key.startswith("B"):
        p["connect_timeout"] = positive(cfg.get("ble_timeout_seconds", 210), "ble_timeout_seconds")
        if key not in ("B01", "B02"):
            p["rules"] = sleep_rules(usb)
            history = cfg.get("sleep_lookback_seconds", 0)
            if type(history) is not int or history < 0:
                raise ValueError("sleep_lookback_seconds 须为非负整数")
            p["history"] = history
        return p

    rows = scenarios()
    row = deepcopy(rows["OTA-" + BASE.get(key, "010")])
    if key == "O03a":
        row["commands"].insert(0, rows["OTA-001"]["commands"][0])
    if key == "O13":
        row["commands"] = [rows["OTA-007"]["commands"][0]] * 3 + row["commands"]
    cmds = prepare(row, cfg)
    if key == "O02":
        second = deepcopy(cfg)
        second["ota"]["SM02"]["mac"] = p["b"]
        cmds.extend(prepare(row, second))
        # 协议未约定并发是否应拒绝第二台，先保留实际结果。
        cmds[1]["assertions"] = []
    if key in ("O04", "O12"):
        cmds.extend(prepare(row, cfg))
        if key == "O04":
            cmds[0]["assertions"] = []
    if key == "O09":
        wrong = sc.get("url", "")
        if not wrong or wrong == sm["url"]:
            raise ValueError("需要独立、已确认的 SC02 固件 URL")
        selected = deepcopy(cfg)
        selected["ota"]["SM02"]["url"] = wrong
        cmds = prepare(row, selected)
        cmds[0].update(assertions=[], expect="observe")
    if key == "O10":
        missing = prepare(rows["OTA-010"], cfg)[0]
        missing["request"]["payload"]["device"] = [{}]
        missing.update(expect="rejected", assertions=[], mock="bad_request", timeout=cmds[0]["timeout"])
        cmds.append(missing)
        cmds.extend(prepare(rows["OTA-003-ID"], cfg))
    for cmd in cmds:
        payload = cmd["request"]["payload"]
        if payload.get("target") == "SC02" and normalize_mac(sc["mac"]) in (usb, a):
            raise ValueError("SC02 地址与网关或 SM02 重复")
        if "url" in payload:
            parsed = urlsplit(payload["url"])
            if parsed.port == 0 or any(x.isspace() for x in payload["url"]):
                raise ValueError("固件地址含空白或无效端口")
    return dict(p, row=row, cmds=cmds)


def confirm(text):
    return input(text + "，输入 YES 继续，其他输入停止 > ").strip() == "YES"


def execute(p, cfg):
    key = p["key"]
    emit(f"{key} {CASES[key]}  网关 {p['usb']}")
    for label in ("a", "b", "absent"):
        if label in p:
            emit(f"{label} = {p[label]}")
    if "cmds" in p:
        emit("实机 OTA 无法自动撤销。核对目标、固件兼容性及重刷条件，结束后需复查版本。")
        for i, cmd in enumerate(p["cmds"], 1):
            data = cmd["request"]["payload"]
            emit(f"{i}. {data.get('target', '缺目标')} {data.get('device', '缺设备')} "
                 f"{data.get('url', '缺地址').split('?')[0]}")
    if key == "O07":
        choice = input("1 断开 / 2 连接 / 其他取消 > ").strip()
        if choice not in ("1", "2"):
            return
        p["action"] = "bcgstop" if choice == "1" else "bcgstart"
    if key.startswith("C"):
        emit("将检查或修改网关配置。请保持窗口打开，核对恢复结果。")
        emit({"C05": "filter_rssi=70，net_log_level=9", "C06": "filter_rssi=60 → 75 → 85",
              "C07": "filter_rssi=60 或 75，收到成功后断电"}.get(key, CASES[key]))
    if key.startswith("B"):
        emit("将改变连接状态或读取睡眠数据，报告仅限本地保管。")
    if key in RISK and not confirm("仅限可恢复的隔离测试环境，已准备本地恢复工具和备份"):
        return
    if key == "O09" and input("可能损坏设备！确认专用机，输入 WRONG 加空格和 A 的大写 MAC > ").strip() != "WRONG " + p["a"]:
        return
    if not confirm("确认上述实机操作及设备地址"):
        return
    session = MqttSession(cfg["mqtt"], notify=Console())
    notes, actions = [], []
    started = time()

    def record_confirm(prompt):
        action = dict(action=prompt, confirmed=False, prompted_at=time())
        actions.append(action)
        try:
            action["confirmed"] = confirm(prompt)
            return action["confirmed"]
        finally:
            action["answered_at"] = time()

    result = dict(status="ERROR", reason="执行中断")
    try:
        runner = {"O": run_upgrade, "C": run_config, "B": run_ble}[key[0]]
        result = runner(session, p, notes, record_confirm)
    except WindowClosed as exc:
        result.update(status="UNVERIFIED", reason=str(exc))
    except CheckFailed as exc:
        result.update(status=exc.status, reason=str(exc))
    except (KeyboardInterrupt, EOFError):
        result.update(reason="人工停止，已提交的指令不会撤销，请确认设备状态和配置恢复情况")
    except (TransportError, ValueError, OSError, KeyError, TypeError) as exc:
        result.update(reason=f"{type(exc).__name__}，请检查连接、现场状态及报告")
    finally:
        session.close()
        result.update(mode="LIVE", name=CASES[key], observations=notes, started_at=started,
                      interventions=actions, gateway=p["usb"])
        if key.startswith("O"):
            result.setdefault("attempts", [n for n in notes if isinstance(n, dict) and "internal_id" in n])
        path = write_report(key, result, session.records((0, 0)), ROOT / "reports/special")
        emit(f"{result['status']} {result.get('reason', '')}  恢复检查 {result.get('restore', '无')}")
        emit(f"Allure 结果 {path / 'allure-results'}")
    if input("输入 1 打开本次 Allure 报告，直接回车返回首页 > ").strip() == "1":
        serve(path / "allure-results")


def menu(choose):
    while True:
        section = choose("专项 29 项", ["OTA 14 项", "配置 8 项", "蓝牙与睡眠 7 项",
                                    "本地配置预检（不联网）", "优先五项（含两条恢复路径）"])
        if section is None:
            return
        if section == 3:
            cfg = load_config()
            blocked = 0
            for key, label in CASES.items():
                try:
                    plan(key, cfg)
                except (ValueError, KeyError, TypeError, OSError) as exc:
                    blocked += 1
                    emit(f"{key} {label} · 阻塞 {exc}")
                else:
                    emit(f"{key} {label} · 参数就绪，未验证实机")
            emit(f"共 {len(CASES)} 项，参数就绪 {len(CASES)-blocked} 项，阻塞 {blocked} 项。未连接实机。")
            continue
        keys = (["O03a", "O03b", "O01", "O02", "O06", "O07"] if section == 4 else
                [k for k in CASES if k.startswith("OCB"[section])])
        index = choose("选择单项", [f"{k} {CASES[k]}" for k in keys])
        if index is not None:
            cfg = load_config()
            execute(plan(keys[index], cfg), cfg)
            return
