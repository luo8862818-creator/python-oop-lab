import json
from dataclasses import asdict
from pathlib import Path
from time import time

from jinja2 import Environment

from bedband.report.html_report import stamp
from bedband.time_utils import run_id_for
from ..config_loader import ROOT
from ..mqtt.matcher import decode


def redact(value):
    if isinstance(value, dict):
        if isinstance(value.get("url"), str) and "?" in value["url"]:
            value = dict(value, url=value["url"].split("?", 1)[0] + "?***")
        return {k: "***" if any(word in k.lower() for word in
                               ("password", "passwd", "pwd", "secret", "token", "username"))
                else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def snapshot(task):
    record = asdict(task)
    for key in ("start", "deadline", "ack_deadline"):
        del record[key]
    if isinstance(task.payload, (bytes, str)):
        raw = task.payload if isinstance(task.payload, bytes) else task.payload.encode()
        record["payload"] = decode(raw)
    return record


PAGE = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ r.case_id }} · 网关收发记录</title>
<style>
body{max-width:860px;margin:32px auto;padding:0 16px;color:#172d44;background:#f4f7fa;font:16px/1.6 system-ui}
h1{font-size:21px;margin:6px 0}small,time{color:#506477;font-size:13px}
article{background:white;border:1px solid #dbe5ec;border-radius:12px;margin:14px 0;padding:14px 18px}
summary{cursor:pointer;overflow-wrap:anywhere;padding:7px 0}
b{color:#165dac;margin-right:10px}.rx,.ok{color:#08745c}.warn{color:#a53816}
pre{padding:12px;background:#f1f5f9;white-space:pre-wrap;overflow-wrap:anywhere;font-size:14px}
time{float:right}code{overflow-wrap:anywhere}details+details{border-top:1px solid #edf1f5}
</style>
{% macro packet(direction, topic, payload, when, text) %}
<details><summary><time>{{ stamp(when, True) }}</time>
<b class="{{ 'rx' if direction == '收到' else '' }}">{{ direction }}</b>{{ text }}</summary>
<code>{{ topic }}</code><pre>{{ pretty(payload) }}</pre></details>
{% endmacro %}
<small>{{ '实机' if r.get('mode') == 'LIVE' else '离线模拟' if r.get('mode') == 'OFFLINE' else '网关' }}
 · {{ r.run_id[:10] }} · {{ r.case_id }}</small>
<h1>{{ r.get('name') or r.get('command') or '网关测试' }} ·
<span class="{{ 'ok' if r.status == 'PASS' else 'warn' }}">{{ '通过' if r.status == 'PASS' else r.status }}</span></h1>
{% if r.reason %}<p class="warn">{{ r.reason }}</p>{% endif %}
{% if r.get('restore') == 'VERIFIED' %}<strong class="ok">已恢复原配置，GET 已确认</strong>
{% elif r.get('restore') == 'FAILED' %}<strong class="warn">恢复未确认，请检查网关</strong>{% endif %}
<p><small>点击发送或收到的记录，查看 MQTT 主题和完整报文（敏感字段已隐藏）。</small></p>
{% for t, replies in groups %}
<article>
{{ packet('发送' if t.submitted else '未发出', t.topic, t.payload, t.started_at, describe(t.payload, t.topic, False)) }}
{% for e in replies %}
{{ packet('收到', e.topic, e.payload, e.received_at, describe(e.payload, e.topic, True)) }}
{% else %}{% if t.submitted %}<p class="warn">未收到匹配回复</p>{% endif %}{% endfor %}
{% if t.reason %}<small class="warn">{{ t.reason }}</small>{% endif %}
</article>
{% else %}<p>没有发出指令。</p>{% endfor %}
{% if other %}<details><summary>其他收到的消息（{{ other|length }}）</summary>
{% for e in other %}{{ packet('收到', e.topic, e.payload, e.received_at, e.kind) }}{% endfor %}</details>{% endif %}
</html>"""


def describe(payload, topic, received):
    if not isinstance(payload, dict):
        return "无法解析报文"
    parts = []
    if not received:
        parts.append(topic.split("/")[3] if topic.startswith("VS/DOWNLINK/GE/") else topic)
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if data.get("action"):
        parts.append(str(data["action"]).upper())
    if "result" in payload:
        parts.append(f"result = {payload['result']}")
    fields = {"filter_rssi": "RSSI", "env_report_enable": "环境上报", "env_report_interval": "上报周期",
              "target": "目标", "mac": "外设", "downloadPercent": "下载", "transferPercent": "传输"}
    if not received and "/CONFIG/" in topic:
        fields = {k: fields.get(k, k) for k in data if k not in ("action", "taskId", "usbmac")}
    for key, label in fields.items():
        if key in data and not isinstance(data[key], (dict, list)):
            parts.append(f"{label} = {data[key]}")
    return " · ".join(parts) or "查看报文"


def render_html(path, report, events):
    # 以内部任务编号关联，重复 taskId 和并发回包不能按先后顺序猜测归属。
    replies = {task["internal_id"]: [] for task in report["tasks"]}
    other = []
    for event in events:
        ids = event.get("candidates", [])
        if event["kind"] == "MATCHED" and len(ids) == 1 and ids[0] in replies:
            replies[ids[0]].append(event)
        else:
            other.append(event)
    groups = [(t, replies[t["internal_id"]]) for t in report["tasks"]]
    html = Environment(autoescape=True).from_string(PAGE).render(
        r=report, groups=groups, other=other, pretty=pretty, stamp=stamp, describe=describe)
    (path / "report.html").write_text(html, encoding="utf8")


def pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def write_report(case_id, result, executor, directory=ROOT / "reports"):
    run_id = run_id_for(time())
    path = Path(directory) / run_id
    path.mkdir(parents=True, exist_ok=False)
    events = redact(executor.events)
    report = redact(dict(result, case_id=case_id, run_id=run_id, qos=executor.settings.get("qos"),
                         tasks=[snapshot(t) for t in executor.tasks], event_count=len(events)))
    summary = pretty(report)
    (path / "report.json").write_text(summary, encoding="utf8")
    with (path / "messages.jsonl").open("w", encoding="utf8") as stream:
        for event in events:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    render_html(path, report, events)
    return path
