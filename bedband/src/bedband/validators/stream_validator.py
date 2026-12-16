from collections import Counter
from statistics import fmean


def state_name(code, rules):
    for key, values in rules.items():
        if key.endswith("_codes") and code in values:
            return key.removesuffix("_codes")
    return "reserved"


def validate_stream(channel, rows, config):
    rules = config[channel + "_assertions"]
    broadcast = channel == "broadcast"
    state = config["broadcast_assertions"]["state"]
    times = [r["received_at"] for r in rows]
    gaps = [b - a for a, b in zip(times, times[1:])]
    limit = rules["max_receive_gap_seconds"]
    interruptions = [dict(after=times[i], seconds=g) for i, g in enumerate(gaps)
                     if limit is not None and g > limit]
    errors, levels, transitions = [], [], []
    stages, states, presence_bytes = Counter(), Counter(), Counter()
    frame_count = 0
    if interruptions:
        errors.append(f"接收间隔超过 {limit}s，共 {len(interruptions)} 次")
    for row in rows:
        label = f"消息 {row['message_id']}"
        if broadcast:
            rssi = row["item"].get("rssi")
            try:
                if type(rssi) not in (str, int):
                    raise ValueError
                levels.append(int(rssi))
            except ValueError:
                if rules["check_rssi"]:
                    errors.append(f"{label} RSSI 缺失或非法")
            check_format = rules["check_advertisement_format"]
        else:
            check_format = rules["check_packet_length" if row["length_error"] else "check_bcg_packet_format"]
        if check_format:
            errors.extend(f"{label} {e}" for e in row["errors"])
        if not row["parsed"]:
            continue
        frames = [row["parsed"]] if broadcast else row["parsed"]
        for d in frames:
            frame_count += 1
            if "presence" not in d:
                if d.get("unknown") and check_format:
                    errors.append(f"{label} 未知类型 {d['type']:02X}")
                continue
            name = state_name(d["presence"], state)
            states[name] += 1
            stages[d["sleep_stage"]] += 1
            if not transitions or transitions[-1]["state"] != name:
                transitions.append(dict(state=name, at=row["received_at"]))
            if broadcast:
                if "presence_byte" in d:
                    presence_bytes[d["presence_byte"]] += 1
                if rules["check_device_mac"] and d["mac_suffix"] != row["mac"][-8:]:
                    errors.append(f"{label} 广播 MAC 后四字节不符")
                if rules["check_product_code"] and d["product"] != rules["expected_product_code"]:
                    errors.append(f"{label} 产品代号 {d['product']} 不符")
                stage_check = rules["sleep_stage"]["enabled"]
                allowed = rules["sleep_stage"]["allowed_values"]
                state_check = state["enabled"]
            else:
                stage_check = rules["check_sleep_stage"]
                allowed = rules["allowed_sleep_stages"]
                state_check = rules["check_in_bed_state"]
            if stage_check and d["sleep_stage"] not in allowed:
                errors.append(f"{label} 睡眠阶段 {d['sleep_stage']} 不符")
            if state_check and name == "reserved":
                errors.append(f"{label} 保留在位状态 {d['presence']}")
            minimum = rules["min_signal_quality"]
            if minimum is not None and (d["quality"] < minimum or d["quality"] > 100):
                errors.append(f"{label} 信号质量 {d['quality']} 不符")
    if broadcast:
        minimum = rules["min_messages_per_device"]
        if not rows and rules["require_all_devices_seen"]:
            errors.append("未收到广播")
        if rows and minimum is not None and len(rows) < minimum:
            errors.append(f"广播少于 {minimum} 条")
        if state["enabled"] and rows:
            for key, label in (("in_bed", "在床"), ("out_of_bed", "离床"), ("sleep", "休眠通知")):
                if state[f"require_{key}_state_seen"] and not states[key]:
                    errors.append(f"未观察到{label}（{key}）")
            if state["check_state_transition"]:
                changes = [t["state"] for t in transitions if t["state"] in ("in_bed", "out_of_bed")]
                if len(set(changes)) < 2:
                    errors.append("未观察到在床与离床切换")
    elif not rows and rules["require_all_target_devices"] and rules["require_data_after_connection"]:
        errors.append("未收到连接数据")
    verified = bool(frame_count) and (broadcast or bool(states) or
                                      not (rules["check_in_bed_state"] or rules["check_sleep_stage"]
                                           or rules["min_signal_quality"] is not None))
    status = "FAIL" if errors else "PASS" if verified else "UNVERIFIED"
    if not rules["enabled"]:
        status, errors = "DISABLED", []
    return dict(status=status, count=len(rows), frames=frame_count, errors=errors,
                reason="缺少有效数据或所需的算法结果" if status == "UNVERIFIED" else None,
                first_at=times[0] if times else None, last_at=times[-1] if times else None,
                intervals=gaps, max_gap=max(gaps, default=None), mean_gap=fmean(gaps) if gaps else None,
                interruptions=interruptions, gap_limit=limit, rssi=levels,
                states=dict(states), stages=dict(stages), transitions=transitions,
                presence_bytes=dict(sorted(presence_bytes.items())))
