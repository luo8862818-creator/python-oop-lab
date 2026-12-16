"""从已保存的完整报告补导 HTML，不连接 MQTT，不改原始报告。"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from bedband.mqtt.message_collector import count_outside
from bedband.protocol.mac_utils import normalize_mac
from bedband.report.html_report import write_html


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
    return write_html(report, path.with_suffix(".html"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path, help="report_*.json 文件路径")
    for path in parser.parse_args().reports:
        print(export(path))
