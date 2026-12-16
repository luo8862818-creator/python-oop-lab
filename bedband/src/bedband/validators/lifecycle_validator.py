"""只报告观测证据。连接数据沉默不能证明 BLE 断开。"""


def validate_lifecycle(streams, config, now, interruptions=()):
    rules = config["sleep_lifecycle_assertions"]
    out = config["broadcast_assertions"]["state"]["out_of_bed_codes"]
    timeout = rules["leave_bed_timeout_seconds"]
    window = rules["sleep_notice_window_seconds"]
    grace = rules["post_notice_grace_seconds"]
    gap = rules["max_observation_gap_seconds"]
    events = []
    notices = []
    for channel in ("broadcast", "connected_data"):
        for row in streams.get(channel, []):
            data = row["parsed"]
            frames = [data] if isinstance(data, dict) else data or []
            for frame in frames:
                if "presence" in frame:
                    events.append((row["received_at"], row["message_id"], channel, frame["presence"]))
    events.sort(key=lambda e: e[:2])
    first = start = previous = source = None
    episodes, errors = [], []

    def interrupted(a, b):
        return any(a <= entry["received_at"] <= b for entry in interruptions)

    def episode(at, channel, notice):
        due = start + timeout if start is not None else None
        timing = "UNVERIFIED"
        if due is not None and notice:
            timing = "PASS" if due <= at <= due + window else "FAIL"
        elif due is not None and at > due + window:
            timing = "FAIL"
        if timing == "FAIL" and rules["timing_mode"] == "strict":
            errors.append(f"{channel} 离床起点 {start}，休眠通知不在规定窗口")
        episodes.append(dict(channel=channel, continuous_leave_at=start, due_at=due,
                             threshold_reached_at=due if due is not None and at >= due else None,
                             notice_at=at if notice else None, timing=timing,
                             broadcast_stopped=None, ble_disconnected=None,
                             further_sleep="UNVERIFIED"))

    for at, _, channel, code in events:
        if previous is not None and (interrupted(previous, at) or
                                     (gap is not None and at - previous > gap)):
            start = None
        if code in out:
            if first is None:
                first = at
            if start is None:
                start = at
            source = channel
        elif code == rules["expected_sleep_status"]:
            notices.append(dict(channel=channel, at=at))
            if start is not None or not episodes or episodes[-1]["channel"] != channel or (
                    episodes[-1]["notice_at"] is None or at - episodes[-1]["notice_at"] > window):
                episode(at, channel, True)
            start = None
        else:
            if start is not None and previous >= start + timeout:
                episode(previous, source, False)
            start = None
        previous = at
    if start is not None:
        # 没有后续状态报文时不将采集结束时间冒充持续离床的证据。
        episode(previous, source, False)

    broadcasts = [r["received_at"] for r in streams.get("broadcast", [])]
    for ep in episodes:
        at = ep["notice_at"]
        if at is None or ep["channel"] != "broadcast":
            continue
        cutoff = at + window
        until = cutoff + grace
        if now >= until and not interrupted(at, until):
            ep["broadcast_stopped"] = not any(cutoff < t <= until for t in broadcasts)
            if not ep["broadcast_stopped"] and rules["timing_mode"] == "strict":
                if not any(cutoff < t <= until and code != rules["expected_sleep_status"]
                           for t, _, _, code in events):
                    errors.append(f"休眠通知 {at} 后广播仍持续")
    status = "FAIL" if errors else "UNVERIFIED"
    if not rules["enabled"]:
        status, errors = "DISABLED", []
    return dict(status=status, errors=errors, first_leave_at=first, notices=notices,
                sleep_status_seen=bool(notices), episodes=episodes,
                connected_notice_seen=any(n["channel"] == "connected_data" for n in notices),
                reason="可观察通知及广播静默，缺少进一步休眠或自动断连的直接证据")
