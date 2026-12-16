# 床带 MQTT 自动化测试

在项目根目录执行下列 PowerShell 命令。默认只订阅 MQTT。只有运行 `--live-sleep`、配置 `sleep_trigger: enter` 并在监听期间按回车，脚本才会向本轮目标发出历史睡眠同步请求。广播和综合测试始终只监听。

## 设置睡眠监听时长和触发方式

修改 [本地配置](config/bedband.yaml) 中已有的 `capture` 字段，保留其他配置。以下示例监听 30 分钟，起床后由操作员按回车发出请求。

```yaml
capture:
  sleep_duration_seconds: 1800
  sleep_trigger: enter
```

- `miniapp` 为默认值。脚本只监听，等待小程序或后台发出指令。起身本身不会使脚本发送指令。
- `enter` 需要交互式 PowerShell 和 `pytest -s`。看到“订阅已确认”后开始测试，起床后在该终端按一次回车。即使床带仍报未知也能发送。每个本轮目标得到独立的 UUIDv4，同一轮重复按键、重连都不会再次发出。无需同时用小程序同步。
- `sleep_duration_seconds` 是整个监听窗口，包含起床后等待网关回包的时间。建议留出回包时间，避免在倒计时最后几秒触发。命令行 `--sleep-seconds` 优先。旧配置缺此项时沿用 `duration_seconds`。`sleep_sync_timeout_seconds` 是从首包算起的单个任务超时。

脚本按网关 V1.6 第 3.1.2 节示例 5，向配置网关的精确连接主题发送 SM02 的 `datasync`（QoS 0，不保留）。请求起点为首次订阅确认，终点和 RTC 当前时间为按键时刻，使用 Unix 毫秒。东八区按每 15 分钟一单位编码为 32（0x20）。网关需要允许发布该主题。报告按目标 MAC 和本轮任务 ID 核验，收到自身指令回送时只计一次。提交成功仍需核对同步包和尾包。

## 什么时候起身、什么时候操作小程序

- **测广播切换**。看到“订阅已确认”后，逐条确认终端出现“安静在位”或“体动”，再起身离床，等对应 MAC 显示“无人”。“未知”不算离床。默认四条床带都需要在同一轮内出现过在床和离床。
- **只测历史同步**。根据配置选择小程序或回车触发，关注 `datasync`、同步包和尾包，只有实时波形不能证明历史同步成功。若只操作一条，使用下方的 `--sleep-mac` 指定它。模组默认在持续离位 30 秒后开始休眠通知，约 10 秒后可能停止广播，起床后请及时触发。
- **两项都测**。可在两个终端分别运行下方两条监听命令，等两边订阅确认后，在广播窗口内完成在床、离床切换，在同步窗口内触发历史同步。到时后才发生的动作不会补入报告。操作完成后让监听自然结束。

## 提前停止监听

在运行监听的终端按一次 **Ctrl+C**，等待打印报告路径后再关闭终端。两个终端分别监听时，分别停止。默认保留 HTML 和 JSON，结束方式显示“手动停止”。即使最后看到 Pytest 的 `KeyboardInterrupt`，也可以打开上方已保存的报告。直接关窗口、强制结束进程或写入时反复中断可能丢失报告。

提前停止时保留已完成的任务结果。缺少必测数据或有错误时整轮仍可能失败，原本能通过的整轮标为“未验证”。正式验收请让倒计时自然结束。

## 查看 HTML 报告

真实采集结束后，终端会显示 `bedband/reports/report_<运行编号>.html` 路径。用浏览器直接打开即可，无需联网。点击任务行查看详细信息，打印或另存为 PDF 时会自动展开任务。可用以下命令打开最新报告。

```powershell
Get-ChildItem bedband/reports/report_*.html | Sort-Object LastWriteTime -Descending | Select-Object -First 1 | Invoke-Item
```

- 报告和日志的文件名使用上海时间（Asia/Shanghai，UTC+8），例如 `report_2026-12-15_13-33-19.742430.html`。小数部分为微秒，用于区分同一秒开始的采集。旧文件名末尾的 `Z` 表示 UTC，仍可离线补导。
- 测试开始时间取创建采集器的时刻，可能包含等待操作员确认的时间。采集信息另列第一次订阅确认、计划监听时长和确认至结束的时间。重连不重置计时。按 Ctrl+C 正常中断会保留报告并标记手动停止，强制终止进程可能无法保存。
- 在设备表查看各 MAC 的同步结果、下发与响应次数、完成任务数、包数、数据条目、收包范围及缺包数。展开任务可查看首包、结束标记包、末次收包、包序号、重复及乱序。无包的任务与明确失败的任务分开显示。
- 历史请求范围取自脚本本地提交记录或监听到的 datasync 指令中的 `start_timestamp` 和 `end_timestamp`（毫秒）。缺少记录时显示未记录。请求和收包区间都不能证明实际入睡时长。
- 整轮结果沿用配置的验收规则。首页将异常响应、部分完成和未回包单独标出。目标列表外的连接与同步只显示计数和时段，不参加验收；明确排除的设备不在该表展示。
- `report.html` 独立控制 HTML 输出，旧配置未设置时沿用 `report.json` 的开关。已有环境若缺少 Jinja2，请执行 `python -m pip install -r bedband/requirements.txt`。

旧 JSON 可以离线补导为同名 HTML。程序只读取完整报告和对应的本地原始日志，不访问 MQTT。旧版起止时间取自运行编号和评估时刻。

```powershell
python bedband/export_html.py bedband/reports/report_20261215T050505_944212Z.json
```

## 查看连接指令、响应和历史睡眠同步

在已配置 MQTT 的环境中运行以下命令，验收配置中的全部目标床带。只测一条时，在末尾追加 `--sleep-mac C4D10400009E`，换成实际操作的 MAC。

```powershell
python -m pytest -vs -c bedband/pytest.ini bedband/testcases/integration --live-sleep
```

等终端显示“订阅已确认”后再操作。默认监听 600 秒，用 `--sleep-seconds 120` 可改成本轮 120 秒。同步监听不要求离床，也不订阅广播。需要同时看广播时可另开终端。

`--live-sleep` 默认加载 [历史帧校验配置](config/sleep_history.yaml)。将其中的 `sleep_sync_assertions.history_frames.enabled` 设为 `false` 可只验收外层。广播模式不读取该文件。

在 HTML 的“同步任务详情”展开对应 MAC 和任务 ID，分别查看 MQTT 包校验和历史帧校验。每包的 `syncDataCnt` 包含开始和结束标志，有效帧数排除这两个标志。即使包齐且尾包为 `complete`，启用内层校验后，缺帧、重复、乱序、数量不符或无法识别的历史帧都会使任务失败。例如“MQTT PASS，历史帧 FAIL，缺失 0001，期望 3 条，实际 2 条”。JSON 任务中的 `mqtt_status` 和 `history` 分别保存两层结果。

| 终端提示 | 对应 V1.6 主题（省略网关 MAC 后缀） | 怎么看 |
| --- | --- | --- |
| 后台下发 | `VS/DOWNLINK/GE/CONNECT` | `bcgstart` 获取实时波形，`bcgstop` 断开，`datasync` 请求同步历史睡眠数据。只能确认后台发出了指令，无法辨别具体发起客户端。 |
| 网关响应 | `VS/UPLINK/GE/CONNECT/RSP` | 比对 MAC、action 和 taskId，`result=1` 表示操作成功，`0` 表示失败。 |
| 实时数据 | `VS/UPLINK/GE/CONNECT/DATA` | 显示帧类型和算法帧中的睡眠阶段。此主题没有 taskId，只能按设备和时间核对。 |
| 睡眠同步 | `VS/UPLINK/GE/CONNECT/SYNC/DATA` | `connResult=0` 表示连接失败。检查 `connResult=1`、包序号、记录数和尾包。最后一包需有 `isEnd=True` 和 `syncResult=complete`，以任务最终校验为准。 |

每 10 秒输出分项计数。验收仅针对历史同步任务，实时波形与连接响应独立展示。报告的 `devices.<MAC>.connection_events` 按设备、taskId 和 action 汇总指令与响应，缺少其中一步会单独显示。没有观察到消息时，先核对时间窗口、网关、目标 MAC 和订阅权限。仅凭缺报无法断定小程序是否操作成功。

报告末尾“采集信息”和 JSON 的 `channel_messages` 按主题统计收到的 MQTT 消息，包含保留消息，计数发生在解析和目标设备筛选之前。若全部为 0，先核实小程序或后台是否向本轮网关下发同步请求。若主题有消息但设备表为 0，再查设备清单、保留标志和解析错误。

仅此模式额外订阅指定网关的精确连接下行主题。下行不保存完整原文，只记录目标设备的指令类型、任务和设备标识、接收信息以及历史请求时间范围。上行日志按本地配置保存。

## 只监听真实广播

在已安装依赖并填写好 `bedband/config/bedband.yaml` 的环境中，从项目根目录运行。

```powershell
python -m pytest -s -c bedband/pytest.ini bedband/testcases/integration --live-broadcast
```

此命令立即连接 MQTT，只订阅网关的广播主题。收到订阅确认后开始计时，默认监听 600 秒。要短测，可在命令末尾加 `--broadcast-seconds 30`。这两个选项只影响本次运行，无需设置 `BEDBAND_LIVE`，无需用小程序连接或同步。

每收到一条目标床带广播，终端就显示时间、MAC、RSSI、在位状态和原始 Data[9]。模组协议 2.1.1 中低四位表示在位状态，睡眠带的 0x40 为未知，0x41 为无人，0x42 为安静在位，0x43 为体动，0x44 为重物，0x4F 为休眠通知。每 10 秒显示剩余时间、MQTT 消息数和目标广播条数。一条 MQTT 消息可以包含多条广播。默认验收要求每条床带都出现过在床和离床，请在监听期间逐条切换。

## 离线验证（不连接网关）

建议使用 Python 3.10 或更新版本。在当前机器已用 Python 3.12 验证。首次部署可单独建环境。

```powershell
python -m venv bedband/.venv
$py = ".\bedband\.venv\Scripts\python.exe"
& $py -m pip install -r bedband/requirements.txt
& $py -m pytest -c bedband/pytest.ini bedband/testcases/unit -q
& $py -m pytest -c bedband/pytest.ini bedband/testcases/unit/case_sync_sequence.py -q
& $py -m pytest -c bedband/pytest.ini bedband/testcases/unit/case_sleep_history.py -q
```

若当前 Python 已安装依赖，直接用 `python` 代替 `& $py`。本工作区也可使用根目录的 `.venv\Scripts\python.exe`，本次单独安装的 Paho 位于 `bedband/.deps/`。运行时会将该目录加入测试搜索路径。两个本地依赖目录都不提交。

## 接入真实网关并测试完整流程

1. 打开本地 `bedband/config/bedband.yaml`。如果刚克隆项目，先在同一目录复制 [空白配置示例](config/bedband.example.yaml) 并将副本命名为 `bedband.yaml`。根目录的 `.gitignore` 已忽略本地配置。离线测试只读示例文件，请保持示例中的账号和密码为空。
2. 在本地文件的 `mqtt` 下直接填写 `host`、`port`、`username`、`password`。字符串保留单引号，内容中的单引号写两次。匿名服务可留空账号和密码。默认 1883、QoS 0、TLS 关闭。当前网关 4851FFFFFF01，目标为床带 2 至 5，排除 C4D10400007D。可设置 `BEDBAND_CONFIG` 指向其他配置路径，其他路径需自行确认 Git 忽略规则。
3. 在交互终端运行下列命令。未显式启用时集成用例跳过。默认按回车后等待 5 秒再连接，首次收到全部订阅确认后开始计时。无人值守时将 `capture.wait_for_operator_trigger` 设为 `false`。

```powershell
$env:BEDBAND_LIVE = "1"
try {
    & $py -m pytest -s -c bedband/pytest.ini bedband/testcases/integration -m integration -rs
} finally {
    Remove-Item Env:BEDBAND_LIVE
}
```

4. 等待“订阅已确认”，先让每台床带广播，分别观察在床和离床切换。用小程序逐台执行连接、初始化和同步。保留足够时间观察离床、休眠通知和通知后的广播情况。广播及连接两种休眠路径可分轮测试。整个窗口持续采集，即使收到最后一包也继续检查同任务的后续数据。
5. 默认采集 600 秒，每个同步任务的超时独立为 120 秒。客户端掉线后按配置重试并重新订阅。采集窗口不会因重连而重置。保留消息写原始日志，但不计入本轮实时验收。

## 判定规则

| 范围 | 默认判定和配置 |
| --- | --- |
| 广播 | 每台至少一条，检查 RSSI、厂商结构、MAC 后四字节、产品号、在床与离床切换。睡眠阶段取 Data[7] 高四位，在位码取 Data[9] 低四位。重物、未知和保留值均不计作有人。 |
| 连接 | 按 TYPE、LENGTH、VALUE 解析，支持多帧、波形、加速度、电量、算法结果和命令响应。默认仅有波形时，所需状态和阶段均标为未验证。 |
| 间隔和质量 | 两个通道分别统计相邻接收间隔。配置各自的 `max_receive_gap_seconds` 和 `min_signal_quality` 即可启用阈值。设为 `null` 仅统计。 |
| 同步 | 按规范化 MAC 与 taskId 隔离。UUIDv4、字段类型、连接结果、数据数量、十六进制、实际到达顺序、缺失、重复、结束标志和结果分别校验。允许空尾包，整个任务至少有一条记录。失败连接无需后续字段。 |
| 完成 | 每台至少一个成功任务。关掉部分结束检查只减少对应失败项，缺少唯一末尾标记或完成结果的任务仍不能认定成功。缺口按配置起点至已知最大序号计算，末尾未知包数不会虚构。超大缺口用闭区间显示。 |
| 重叠 | 用接收时间计算不同设备的任务交集。无结束标记时只统计到最后一次上报。默认允许串行完成。开启 `require_overlapping_tasks` 要求至少一对跨设备成功任务有正时长交集。任务重叠不能证明 BLE 同时连接。 |
| 休眠 | 默认离床 30 秒，通知窗口 10 秒，之后再观察 10 秒。状态 15 表示收到休眠通知。窗口内无广播只能证明观测到静默，自动断连及进一步休眠仍需独立证据。网络中断或超过配置的观测间隔会打断连续性。 |

`observe` 模式单列休眠证据，不影响其他必测项。切换到 `strict` 后，已观察到的时序违规会失败，证据不足会保留 `UNVERIFIED`。目前三个数据主题无法直接证明进入深层休眠，严格模式下完整休眠路径不能据此通过。可选连接响应主题只记录原文。缺少必测数据时按规则失败或未验证，未验证对应 Pytest 跳过。单项关闭显示 `DISABLED`。停用一个主题时，如本轮不验收它，请同时关闭对应断言。放宽全设备要求时需同时检查各通道独立的必达选项，已发现的错误仍会报告。

## 日志与定位

- `logs/mqtt_raw_<运行编号>.jsonl` 按到达顺序保存完整载荷，无法解码的字节使用 Base64。此文件包含原始数组中的非目标设备。只有目标设备进入解析日志和统计。
- 在 `logs/<通道>_<运行编号>.jsonl` 和 `logs/error_<运行编号>.jsonl` 中通过 `message_id`、`index`、MAC、taskId、pkgSeq 对照原文和错误。时间戳为 Unix 秒。
- `reports/report_<运行编号>.json` 保存完整结果，另有设备统计和失败详情。输出由 `report` 各开关控制。原始数据可能含设备标识和体征，请在本地按需保留。日志、报告均已排除在 Git 外。
- 根目录仍以 `python -m pytest tests` 运行 HTTP 测试。床带文件命名为 `case_*.py`，使用独立配置发现。

## 协议依据和待确认项

- USB 蓝牙网关接口协议 V1.6 第 3.1 节。离线 [网关样本](fixtures/mqtt_samples/gateway_v16.json) 来自其中的非 BCG 广播、连接波形、三包同步和连接失败示例。抽取时移除了 JSON 尾逗号。示例网关与现场网关不同。历史帧仅识别样本中的 E3 开始标志、两种数据帧及结束标志，核对从 0000 开始的序号和结束帧声明的数量，不解析序号后的睡眠载荷。
- VS-BM03-4X V1.0.5 第 2.1.1、3.4 和 3.5.1 节。BCG 广播和算法测试数据按字段表构造。厂商段使用文档的 ASCII “VS” 顺序，adv 与 scan 分开解析。仓储模式 Data[16] 表示电压，性能和省电模式下表示 HRV 质量。
- 算法结果按明细表解析 20 字节基础字段与 8 字节 AHI 事件。AHI 的两个双字节值默认保留原始 hex，确认后将 `ahi_byte_order` 设为 `big` 或 `little`。附加字节原样记录。加速度正文列出序号和温度各一字节，但点数公式只扣一字节，当前按正文校验三轴边界。设备信息协议代号表格与正文示例不一致，保留实收值。
- 如遇实际报文与协议冲突，请按原始日志核对固件和协议版本。离线及本机模拟结果均不代表真实设备验收。
