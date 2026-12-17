"""查看本地 Allure 报告，或从完整 JSON 补导，不连接 MQTT。"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from bedband.mqtt.message_collector import count_outside
from bedband.protocol.mac_utils import normalize_mac
from bedband.report.summary import export_report
from bedband.report.allure_report import serve

ROOT = Path(__file__).resolve().parent


def export(path):
    report = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or "run_id" not in report or "devices" not in report:
        raise ValueError(f"请选择完整的 report_*.json 文件：{path}")
    raw = path.parent.parent / "logs" / ("mqtt_raw_" + path.stem.removeprefix("report_") + ".jsonl")
    if "outside" not in report and raw.is_file():
        report["outside"] = {}
        channels = {f"VS/UPLINK/GE/CONNECT/{part}/{report['gateway']}": key
                    for part, key in [("SYNC/DATA", "sleep_sync"), ("RSP", "connect_response")]}
        with raw.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    channel = channels.get(row["topic"])
                    if not channel or row.get("retained"):
                        continue
                    item = json.loads(row["payload"])
                    mac = normalize_mac(item["mac"])
                    if normalize_mac(item["usbmac"]) != report["gateway"]:
                        continue
                    if mac not in report["devices"] and mac not in report["excluded"]:
                        count_outside(report["outside"], mac, channel, item, row["received_at"])
                except (TypeError, ValueError, KeyError):
                    continue
    directory = path.parent / "allure" / path.stem / "allure-results"
    if not any(directory.glob("*-result.json")):
        export_report(directory, report)
    return directory


def history():
    for file in (ROOT / "reports/allure").glob("*/allure-results/*-result.json"):
        try:
            data = json.loads(file.read_text(encoding="utf8"))
            if str(data.get("fullName", "")).startswith("床带.实机."):
                yield data["start"], data["name"], data["status"], file.parent
        except (OSError, ValueError, KeyError, AttributeError):
            continue


def main():
    from bedband.time_utils import stamp
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--history", action="store_true", help="选择历史报告")
    group.add_argument("--latest", action="store_true", help="打开最近一轮采集")
    group.add_argument("--import-json", nargs="+", type=Path, help="补导旧 report_*.json")
    args = parser.parse_args()
    if args.import_json:
        for path in args.import_json:
            print(export(path.resolve()))
        return
    entries = sorted(history(), reverse=True)
    if not entries:
        print("尚无床带实机 Allure 报告，旧报告可用 --import-json 补导。")
        return
    index = 0
    if args.history:
        for i, (start, name, status, _) in enumerate(entries, 1):
            print(f"{i}. {stamp(start / 1000)}  {name}  {status}")
        choice = input("输入报告序号，回车退出 > ").strip()
        if not choice.isdecimal() or not 1 <= int(choice) <= len(entries):
            return
        index = int(choice) - 1
    serve(entries[index][-1])


if __name__ == "__main__":
    main()
