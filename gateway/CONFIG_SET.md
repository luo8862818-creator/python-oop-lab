# CONFIG SET 专项 · 协议 V1.6 §3.1.6、§3.1.7

实际广播过滤、环境上报和重启持久化另见 [配置生效验证](EFFECTS.md)。本文件的普通 SET 入口不会执行重启。

## 从离线示例开始

从项目根目录运行。第一条只看组合修改，第二条运行全部 YAML 和异常恢复测试。离线不会读取本地真实连接信息，也无需真实网关。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_config_set.py -k SET-015 -s -q
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_config_set.py -v -rs
```

[SET 用例](cases/config/set.yaml) 使用 [CONFIG 模板](config/templates.yaml)。每个用例启动独立的内存网关，初始状态来自 GET 样本和 [补充字段](fixtures/mqtt_samples/config_state.yaml)。模拟器根据实际收到的报文决定更新或拒绝，后续 GET 返回它当时保存的状态。实机行为仍需现场验证。

| 编号 | 场景 |
| --- | --- |
| SET-001～003 | RSSI 单字段设置与合法上下界 |
| SET-004～010 | RSSI 越界、字符串数字、布尔开关、日志等级和占空比越界 |
| SET-011～014 | 无配置参数、缺少 action、usbmac 或 taskId |
| SET-015～016 | RSSI、环境上报和日志等级组合，扫描开关和占空比组合 |
| SET-017 | 合法与非法参数混合，观察是否部分写入 |
| SET-018～021 | null、非法开关、日志组合和扫描占空比下限 |

## 自己编写

在 gateway/cases/config/ 下创建 my_set.yaml，保存为 UTF-8。下面是一条新用例。使用第一条命令并将筛选编号改成 SET-022。

```yaml
- id: SET-022
  name: 改变 RSSI 和日志等级，核对两项后恢复
  override:
    filter_rssi: 82
    net_log_level: 1
  expect: accepted
  assertions:
    - {field: result, op: "==", value: 1}
  verify:
    - {field: filter_rssi, op: "==", value: 82}
    - {field: net_log_level, op: "==", value: 1}
```

- override 是本次写入的配置字段，保留 YAML 原始类型。SET 专项自动生成新的 UUIDv4、usbmac 和 action。delete 在构造后删除指定字段，如 `delete: [action]`。空参数测试可用 `override: {}`。
- expect 使用 accepted、rejected 或 observe。accepted 要求整数 result=1，指定字段全部读回一致；rejected 要求整数 result=0，配置不发生变化。两种情况都要求未指定的字段保持原值。字符串 "1" 和布尔 true 不等于整数 1。
- assertions 检查 SET 响应，verify 检查下一次 GET，均可使用 request. 前缀读取测试 SET 请求。两组附加断言都可省略。模板超时由离线默认 2 秒或实机配置 response_timeout_seconds 决定，用例的 timeout 可按每条指令覆盖。
- SET-014 没有可靠 taskId，SET-017 的混合写入策略在协议中没有明确定义。模拟网关默认拒绝混合请求，另有故障测试模拟只写入部分字段。这两条 YAML 记录为 UNVERIFIED。若其他字段被意外修改或恢复失败，仍会报告失败。

## 修改与恢复边界

当前实现限制可写范围。filter_rssi 为 0～100，env_report_enable、net_log_enable、scan_after_conn_enable 为 0 或 1，net_log_level 为 0～3，scan_duty_after_conn 为 1～50。以上类型均为整数。负向测试可以发送越界或错误类型。其他字段只比较 GET 快照，不开放 MQTT、Wi-Fi、重启参数等写入。配置读回一致不代表广播过滤、上报周期或重启后持久化已通过验证。

1. 原始 GET 必须成功，且将要修改的字段都能取得可恢复的合法原值。缺失时 BLOCKED。正向用例目标与当前值完全一致时 UNVERIFIED，不发送无效果的 SET。
2. SET 仅下发指定字段。按 Topic、taskId 和 usbmac 关联，不要求网关在 SET 响应回显所有配置项。缺少任务编号时使用弱关联，单独观察。
3. 再次 GET，严格比较目标字段及其他返回字段，包括嵌套配置，忽略 taskId、usbmac、action、result 等元数据。报告列出 changed 和 readback。
4. 修改完成、收到异常响应、超时、断言失败或 Ctrl+C 时，程序在 finally 尝试写回本用例涉及的原始字段。拒绝且读回未变时无需额外写入。恢复使用新 taskId，最终 GET 与原快照比较。意外变化的无关字段会出现在 remaining，程序不会擅自覆盖。
5. 网关离线、进程被强制终止或设备延迟处理都可能使恢复无法完成。测试过程中请避免其他人同时修改同一网关。

## 实机配置修改（显式启用）

请先核对本地 gateway/config/gateway.yaml 的 Broker 与 gateway.usbmac。不要将实机参数加入全局 pytest 配置。需要同时指定 --live-config-set 和唯一的 --config-case 编号。禁止并行 worker 和与实机 OTA 同时启用。原有 --live-config-get 只查询。

下面命令会实际修改测试网关的三个字段并尝试恢复，仅供准备好后使用：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/integration/case_live_set.py --live-config-set --config-case SET-015 -s -v -rs
```

实机 SET 前先将目标字段的原值、网关 MAC 和用例编号写入 gateway/reports/config/backups/。备份失败时禁止写入。备份文件不含 Broker 密码。每次执行的 report.html、report.json 和 messages.jsonl 位于 gateway/reports/config/ 的时间目录。

| restore | 排查方式 |
| --- | --- |
| VERIFIED | 最终 GET 与原始状态一致。若恢复响应超时但读回一致，整体仍报告异常 |
| NOT_NEEDED | 尚未下发或拒绝后读回未变化 |
| FAILED | 暂停后续配置测试，核对网关 MAC、备份、remaining 和最新 GET，确认实际状态后按现场流程恢复 |

报告中的 test_status 保留恢复前的判定。请同时查看最终 status 和 restore。强制关闭终端时可能只留下备份，此时请先查询实际配置。
