from collections import Counter, defaultdict

from ..protocol.mac_utils import normalize_mac
from ..protocol.sync_data_parser import packet_errors
from .sleep_history import validate_history


def sequence(values, cfg):
    counts = Counter(values)
    duplicate = [n for n, count in counts.items() if count > 1]
    backwards = [(a, b) for a, b in zip(values, values[1:]) if b < a]
    start = cfg["expected_start"]
    continuous = all(value == start + i for i, value in enumerate(values))
    # 排序仅用于计算缺口，避免对极大跳号分配海量内存。
    cursor = start
    missing = []
    total = 0
    for n in sorted(counts):
        if n > cursor:
            total += n - cursor
            if n - cursor <= 1000:
                missing.extend(range(cursor, n))
            else:
                missing.append({"from": cursor, "to": n - 1})
        cursor = max(cursor, n + 1)
    errors = []
    if cfg["enabled"]:
        if values and values[0] != start:
            errors.append(f"起始 pkgSeq={values[0]}，预期 {start}")
        if cfg["check_continuous"] and not continuous:
            errors.append("pkgSeq 不连续")
        if cfg["check_missing"] and missing:
            errors.append(f"缺包 {missing}")
        if cfg["check_duplicate"] and duplicate:
            errors.append(f"重复包 {duplicate}")
        if cfg["check_arrival_order"] and backwards:
            errors.append(f"乱序 {backwards}")
    return dict(arrival=values, continuous=continuous, missing=missing, missing_count=total,
                duplicates=duplicate, backwards=backwards, errors=errors)


def validate_task(mac, task_id, rows, config, now):
    rules = config["sleep_sync_assertions"]
    marks, errors, seqs = [], [], []
    items = 0
    started, last = rows[0]["received_at"], rows[-1]["received_at"]
    connected = False
    for i, row in enumerate(rows):
        p = row["item"]
        seq = p.get("pkgSeq")
        problems = row["errors"].copy() if "errors" in row else packet_errors(p, rules)
        try:
            if normalize_mac(p.get("mac")) != mac:
                problems.append("MAC 不一致")
            if normalize_mac(p.get("usbmac")) != config["gateway"]["usbmac"]:
                problems.append("usbmac 不一致")
        except ValueError as exc:
            problems.append(str(exc))
        if rules["task"]["check_task_id_consistency"] and p.get("taskId") != task_id:
            problems.append("taskId 不一致")
        errors.extend(f"第{i + 1}包 pkgSeq={seq!r} {e}" for e in problems)
        if p.get("connResult") == 0:
            continue
        connected = True
        if type(seq) is int:
            seqs.append(seq)
        if p.get("isEnd") is True:
            marks.append(i)
        if isinstance(p.get("syncData"), list):
            items += len(p["syncData"])

    stats = sequence(seqs, rules["pkg_seq"])
    errors.extend(stats.pop("errors"))
    end = rules["is_end"]
    final = len(rows) - 1
    if connected and end["enabled"]:
        if end["exactly_one_true"] and len(marks) != 1:
            errors.append(f"isEnd=true 出现 {len(marks)} 次")
        if marks and end["must_be_last"] and marks[-1] != final:
            errors.append("isEnd 未出现在最后一包")
        if marks and end["reject_data_after_end"] and marks[0] < final:
            errors.append(f"结束后仍收到数据 pkgSeq={rows[marks[0]+1]['item'].get('pkgSeq')}")
    data = rules["sync_data"]
    if connected and ((data["require_nonempty_per_task"] and not items) or
                      (data["min_items_per_task"] is not None and items < data["min_items_per_task"])):
        errors.append(f"任务数据量不足 {items}")
    timeout = config["capture"]["sleep_sync_timeout_seconds"]
    ended = rows[marks[0]]["received_at"] if marks else None
    if connected and timeout is not None and (ended if marks else now) - started > timeout:
        errors.append(f"任务超时 {timeout}s")
    complete = (bool(task_id) and marks == [final] and
                rows[-1]["item"].get("syncResult") == rules["sync_result"]["completed"])
    mqtt_status = "FAIL" if errors else "PASS" if complete else "UNVERIFIED"
    history = {"status": "DISABLED"}
    if rules["enabled"] and rules.get("history_frames", {}).get("enabled", False):
        # 连接失败或无法归属任务时，保留外层原因，不虚报缺帧。
        history = validate_history(rows) if connected and task_id else {"status": "UNVERIFIED"}
        if history["status"] == "FAIL":
            errors.append(f"MQTT {mqtt_status}，历史帧 FAIL，" + "，".join(history["errors"]))
    status = "FAIL" if errors else mqtt_status
    return dict(mac=mac, taskId=task_id, status=status, mqtt_status=mqtt_status, history=history,
                started_at=started, ended_at=ended,
                last_result=rows[-1]["item"].get("syncResult"),
                connection_failed=any(row["item"].get("connResult") == 0 for row in rows),
                last_at=last, packets=len(rows), items=items, end_positions=[i + 1 for i in marks],
                errors=errors, **stats)


def validate_sync(mac, rows, config, now):
    rules = config["sleep_sync_assertions"]
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        value = row["item"].get("taskId")
        # 无法归属的报文各自隔离，绝不拼成成功任务。
        key = value if isinstance(value, str) and value.strip() else i
        groups[key].append(row)
    tasks = [validate_task(mac, k if isinstance(k, str) else None, group, config, now)
             for k, group in groups.items()]
    completed = sum(t["status"] == "PASS" for t in tasks)
    errors = [f"taskId={t['taskId']} {e}" for t in tasks for e in t["errors"]]
    minimum = rules["min_completed_tasks_per_device"]
    required = rules["require_all_devices"] or rules["multi_device"]["require_all_devices_completed"]
    if (required and not completed) or (tasks and minimum is not None and completed < minimum):
        errors.append(f"已成功同步 {completed} 次，要求至少 {minimum or 1} 次")
    if not rules["enabled"]:
        status, errors = "DISABLED", []
    elif errors:
        status = "FAIL"
    elif not tasks or any(t["status"] != "PASS" for t in tasks):
        status = "UNVERIFIED"
    else:
        status = "PASS"
    histories = [t["history"] for t in tasks]
    missing_frames = (sum(len(h["missing"]) for h in histories)
                      if histories and all("missing" in h for h in histories) else None)
    return dict(status=status, tasks=tasks, completed=completed, packets=len(rows),
                missing_frames=missing_frames,
                missing_count=sum(t["missing_count"] for t in tasks), errors=errors)
