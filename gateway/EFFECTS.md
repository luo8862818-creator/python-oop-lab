# CONFIG 生效验证与持久化

[四个场景的 YAML](cases/effects/behavior.yaml) 对应协议 V1.6 §3.1.1、§3.1.6～8、§3.1.11～12。每场先 GET 保存原值，每次修改后先检查回读和未改字段，再观察上行消息。最终在 finally 中对本场涉及的字段写回原值，并再次 GET 比对原始快照。

## 离线运行

从项目根目录执行。第一条只跑四个正常场景，第二条还包含故障注入、实机开关和监听测试。无需连接 MQTT 或填写本地配置。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_effects.py -k "EFFECT-0 and not failures" -v -s
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_effects.py -v
```

也可以将第一条的筛选条件改成 `-k EFFECT-004`。模拟器用虚拟时钟推进上报和重启，模拟耗时不能作为实机性能数据。故障测试中 pytest 通过表示框架按预期发现故障并恢复了原始配置。

## 如何判定生效

### EFFECT-001 广播过滤

订阅 `VS/UPLINK/GE/BROADCAST/{USBMAC}`。从同网关 device 数组读取 mac、rssi。测试采用有符号 RSSI ≥ −filter_rssi 的规则，阈值从 90 改为 65 再恢复为 90。协议规定设置范围 0～100，并以负数字符串展示 RSSI，未明确正负换算和临界值，所选规则属于本套用例的假设。不是对等于阈值时行为的独立验证。

实机使用两台持续广播、符合现有扫描掩码的设备，摆放位置保持不变。默认强设备应至少 −60 dBm，弱设备在 −85～−70 dBm 之间。每次忽略头 3 秒，再观察 12 秒。放宽时两台各至少 3 个样本；收紧时强设备仍在，弱设备消失；再次放宽后弱设备重新出现。对照不足记 BLOCKED，明显低于当前阈值的广播记 FAIL。根据广播周期调整 window 和 min_samples。

### EFFECT-002 环境开关

订阅 `VS/UPLINK/GE/ENVIRONMENT/DATA/{USBMAC}`，按 1→0→1 切换 env_report_enable，保持 env_report_interval 为 5 秒。每次等待 2 秒排除切换残留，然后观测 17 秒。两次开启各要求至少 3 条含非空字符串 temperature 和 humidity 的新报文。关闭时要求零条，并再次 GET 验证网关可达。连接中断不会算作静默成功。

### EFFECT-003 环境周期

分别设置 5 秒、10 秒。对每个设置至少获取 4 条有效消息，按接收端单调时钟计算相邻间隔，逐一检查是否在 YAML 指定的 ±1 秒内。容差和样本数是测试条件，协议仅规定单位为秒。报告保留实际间隔。消息丢失、排队和网络抖动也可能导致失败。观测剔除 retained、其他网关、其他主题和窗口外消息，重复标志报文不增加有效样本。

### EFFECT-004 重启持久化

先设置 filter_rssi=72、env_report_enable=1、env_report_interval=8 并回读。若与原配置全部相同，直接记为待确认，不做无意义重启。只允许一次 action=reboot，绝不发送 reset_wifi 或 reset_all。使用主题总表及 §3.1.12 标题的 `VS/UPLINK/GE/REBOOT/RSP/{USBMAC}`，该节示例缺少 GE 路径段，因此仅发送示例短主题的固件会表现为响应超时。

检查重启确认的 taskId、usbmac、action 和整数 result=1。每次用新 taskId 发送 GET 探测，单次等待 2 秒，探测间隔 2 秒，默认恢复窗口 90 秒。至少连续 2 次 GET 未响应、随后重新可达，才进行配置持久化比对。响应丢失也只重试 GET，不重发重启。仅有成功确认却没有不可达窗口时记 UNVERIFIED。

协议没有启动计数器。实机探测属于间接证据，网络丢包可能与重启相似，快速重启也可能被漏掉。若要证明物理重启，请结合现场指示灯、串口或设备日志。恢复后只 GET 检查原值，不会自动执行第二次重启。

## 实机操作

默认实机入口跳过。先按 [配置示例](config/gateway.example.yaml) 填写本地 gateway/config/gateway.yaml 的网关和 Broker 参数。RSSI 场景还需在 effects 下填写 strong_mac、weak_mac，实机不会使用 YAML 的 offline 设备。实机测试会写入配置，测试时请独占该网关。原值缺失或无法安全恢复时不写入，实机修改前先将待改字段备份到 gateway/reports/config/backups/。

以下命令会实际改变网关环境上报开关和周期。只在指定测试网关上执行。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/integration/case_live_effects.py --live-config-set --effect-case EFFECT-002 -v -s -rs
```

切换到 EFFECT-001 或 EFFECT-003 可以检查其他非重启行为。以下命令会实际修改配置并重启一次，会中断网关服务。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/integration/case_live_effects.py --live-config-set --effect-case EFFECT-004 --live-reboot -v -s -rs
```

必须唯一指定用例。不得混合其他实机选项、并行 worker 或把开关设为 pytest 默认参数。测试中断、断电、设备持续离线、强制停止进程都可能阻止恢复。

## 报告

查看 gateway/reports/effects/ 下对应时间目录的 report.html、report.json 和 messages.jsonl。observations 汇总 RSSI 样本、环境报文数与间隔或重启探测结果。test_status 是恢复前结果，最终 status 同时考虑恢复。restore=VERIFIED 表示最终 GET 与原状态一致。若出现 FAILED 或只有原值备份而没有完整报告，暂停后续测试，待设备在线后对照备份检查并恢复。
