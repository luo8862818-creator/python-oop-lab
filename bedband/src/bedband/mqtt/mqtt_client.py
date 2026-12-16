"""Paho 2.x 手动事件循环，默认仅订阅。仅睡眠监听可选回车下发。"""
import sys
import time
from datetime import datetime

from ..time_utils import SHANGHAI
from .sleep_request import enter_pressed, publish_sleep_requests

LABELS = {"broadcast": "目标广播", "connect_command": "后台下发", "connect_response": "网关响应",
          "connected_data": "实时数据", "sleep_sync": "睡眠同步"}


def _show_record(channel, row):
    stamp = datetime.fromtimestamp(row["received_at"], SHANGHAI).strftime("%H:%M:%S")
    item, parsed = row["item"], row["parsed"]
    prefix = f"[{stamp}] {LABELS[channel]} {row['mac']}"
    if channel == "broadcast":
        detail = f"RSSI={item.get('rssi')} " + (
            f"{parsed['presence_name']} Data[9]={parsed['presence_byte']}" if parsed else "解析失败")
    elif channel == "connected_data":
        detail = " ".join(f"{f['name']}({f['stage_name']})" if "stage_name" in f else f["name"]
                          for f in parsed or [])
    elif channel == "sleep_sync":
        data = item.get("syncData")
        detail = (f"taskId={row['taskId']} connResult={item.get('connResult')} pkgSeq={row['pkgSeq']} "
                  f"记录={len(data) if isinstance(data, list) else 0} isEnd={item.get('isEnd')} "
                  f"syncResult={item.get('syncResult')}")
    else:
        detail = f"action={item.get('action')} taskId={row['taskId']}"
        if channel == "connect_response":
            value = item.get("result")
            status = {1: "成功", 0: "失败"}.get(value) if type(value) is int else None
            detail += f" result={value} {status or '未知'}"
    print(prefix, detail, *row["errors"], flush=True)


def make_client(settings):
    from paho.mqtt import client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, reconnect_on_failure=False)
    client.connect_timeout = settings["connect_timeout_seconds"]
    if settings["username"]:
        client.username_pw_set(settings["username"], settings["password"])
    if settings["tls"]:
        client.tls_set()
    return client


def capture(collector, *, client=None, clock=time.monotonic, sleep=time.sleep, progress=False,
            check_enter=None):
    config = collector.config
    m, window = config["mqtt"], config["capture"]
    channels = collector.channels
    subscriptions = [(topic, m["qos"]) for topic in channels]
    only_broadcast = list(channels.values()) == ["broadcast"]
    next_update = None
    counts = dict.fromkeys(channels.values(), 0)
    manual = collector.sleep_trigger == "enter"
    labels = dict(LABELS, connect_command="收到连接指令") if manual else LABELS
    waiting_for_sync = collector.sleep_trigger == "miniapp"
    client = client or make_client(m)
    ready = False
    failure = None
    deadline = None
    retries = 0

    def connected(c, userdata, flags, reason, properties):
        nonlocal failure
        if reason.is_failure:
            failure = f"CONNACK {reason}"
        elif c.subscribe(subscriptions)[0]:
            failure = "提交订阅失败"

    def subscribed(c, userdata, mid, codes, properties):
        nonlocal ready, failure, deadline, next_update
        if len(codes) != len(subscriptions) or any(code.is_failure for code in codes):
            failure = "SUBACK 未确认全部主题"
            return
        ready = True
        if deadline is None:
            collector.subscribed_at = time.time()
            deadline = clock() + window["duration_seconds"]
        if progress:
            next_update = clock() + 10
            if only_broadcast:
                hint = "请在倒计时结束前逐条确认在床（安静在位或体动），再起身，等终端显示无人（离床）。"
            elif manual:
                hint = ("本轮已触发，不重复下发。" if collector.requests else
                        f"回车下发已启用，目标 {', '.join(collector.devices)}。"
                        "起床后在倒计时结束前按一次回车，获取从首次订阅确认到按键时的睡眠数据。")
            elif "connect_command" in counts:
                hint = ("请现在用小程序逐条连接并触发历史睡眠同步（datasync），不要等倒计时结束。"
                        "本轮只监听，不会因离床自动发起同步，也不要求离床。")
            else:
                hint = "请在监听期间用小程序执行原有连接及同步流程。"
            print(f"订阅已确认，剩余 {deadline - clock():.0f} 秒。{hint}按一次 Ctrl+C 可提前停止并保存报告。",
                  flush=True)

    def message(c, userdata, msg):
        rows = collector.receive(msg.topic, msg.payload, retained=msg.retain)
        if progress and rows:
            channel = channels[msg.topic]
            counts[channel] += len(rows)
            if only_broadcast or channel != "broadcast":
                for row in rows:
                    echo = (channel == "connect_command" and row["mac"] in collector.requests and
                            row["taskId"] == collector.requests[row["mac"]]["taskId"])
                    if not echo:
                        _show_record(channel, row)

    client.on_connect = connected
    client.on_subscribe = subscribed
    client.on_message = message
    retry = m["reconnect"]
    try:
        if manual and check_enter is None:
            if not sys.stdin.isatty():
                raise RuntimeError("回车下发需要交互终端，请在 PowerShell 使用 pytest -s 运行")
            check_enter = enter_pressed
        if window["wait_for_operator_trigger"]:
            input("准备好后按回车开始监听，请等待订阅确认再操作小程序。")
        sleep(window["startup_wait_seconds"])
        if progress:
            print(f"正在连接 MQTT，计划监听 {window['duration_seconds']} 秒，主题 {', '.join(channels)}", flush=True)
        while deadline is None or clock() < deadline:
            ready = False
            failure = None
            try:
                rc = (client.reconnect() if retries else
                      client.connect(m["host"], m["port"], m["keepalive"]))
                ack_deadline = clock() + m["connect_timeout_seconds"]
                while not rc and not failure:
                    if deadline is not None and clock() >= deadline:
                        return
                    if not ready and clock() >= ack_deadline:
                        failure = "连接或订阅确认超时"
                        break
                    rc = client.loop(timeout=0.25)
                    if (manual and not collector.requests and ready and not rc and not failure
                            and clock() < deadline and check_enter()):
                        publish_sleep_requests(client, collector, progress=progress)
                    if ready and next_update is not None and clock() >= next_update:
                        summary = "，".join(f"{title} {counts[key]} 条" for key, title in labels.items()
                                           if key in counts)
                        if manual:
                            submitted = sum(r["submitted"] for r in collector.requests.values())
                            note = f"脚本已提交 {submitted} 条" if collector.requests else "等待回车下发"
                            summary = note + "，" + summary
                        print(f"监听中，剩余 {max(0, deadline - clock()):.0f} 秒，"
                              f"MQTT 消息 {collector.messages} 条，{summary}", flush=True)
                        if waiting_for_sync:
                            if not collector.messages and clock() < deadline:
                                print("尚未收到连接或同步消息。请在小程序主动获取历史睡眠数据，"
                                      "并观察是否出现 action=datasync。", flush=True)
                            waiting_for_sync = False
                        next_update = clock() + 10
                failure = failure or f"网络中断 rc={rc}"
            except OSError as exc:
                failure = f"网络异常 {type(exc).__name__} errno={exc.errno}"
            collector.interruptions.append(dict(received_at=time.time(), reason=failure))
            if progress:
                print(f"MQTT {failure}", flush=True)
            if not retry["enabled"] or retries >= retry["max_attempts"]:
                collector.stop_reason = "采集失败"
                collector.error(f"MQTT 采集失败 {failure}", received_at=time.time())
                return
            retries += 1
            sleep(min(2 ** min(retries - 1, 5), 30))
    except KeyboardInterrupt:
        collector.stop_reason = "手动停止"
        raise
    except Exception:
        collector.stop_reason = "采集异常"
        raise
    finally:
        collector.ended_at = time.time()
        if collector.stop_reason is None:
            collector.stop_reason = "到时结束"
        client.disconnect()
