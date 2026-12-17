# USB 蓝牙网关 MQTT 测试

## 安装和查看 Allure 报告

在仓库根目录用项目虚拟环境安装 Python 依赖，网关和床带共用同一组依赖。

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r gateway/requirements.txt
~~~

查看报告还需安装 [Allure 2 CLI（Windows）](https://allurereport.org/docs/v2/install-for-windows/) 和 Java，并将 Allure 的 bin 目录加入 PATH。没有 CLI 时仍可保存结果。

- 双击“网关测试.cmd”，选 **4** 打开最新实机报告，选 **5** 选择历史实机报告。选中只有旧版 JSON 的运行时，程序会在本地补导。原始文件保留。按 Ctrl+C 停止本地查看服务。
- 网关菜单直跑的场景在各自时间目录下保存 allure-results。pytest 每次在 gateway/reports/allure/ 下创建独立时间目录，多个用例共用该轮结果。也可传入 --alluredir 指定目录。复制终端打印的 allure serve 命令即可查看离线或实机报告。
- 按模块和用例编号展开步骤，查看单条指令的请求及唯一匹配的响应。未匹配、重复、迟到、归属不明的消息保留在“MQTT 收包流水”。OTA 另有“升级时间线（上海时间）”。实机 ERROR 对应 Broken，FAIL 和 TIMEOUT 对应 Failed，BLOCKED 和 UNVERIFIED 对应 Skipped。离线用例以 pytest 断言为准。
- 报告包含设备标识、网络参数和部分采集数据，请在本地保管。默认关闭自动附加终端输出，仅附加脱敏后的业务数据。

## 日常使用

蓝牙专项默认等待连接响应 210 秒，可在 `gateway.yaml` 顶层设置 `ble_timeout_seconds`。B03～B05 需要多包历史。只有一包时，报告会显示本次同步校验结果，干预步骤标为条件不足。可设置 `sleep_lookback_seconds` 将 B03～B07 的起点向前延长指定秒数，默认只采集本轮。C01～C03 拒绝后检查回读与广播，C06 检查连续写入、最终值与实际广播 RSSI。

O06、O13 仅对内置无效地址接受同一任务、网关和型号的精简失败终报，报告会注明未上报失败阶段。O03a、O03b 缺失设备地址或 O10 缺失关联任务号时，需核对现场日志再决定是否继续，未确认的响应仍不计通过。

双击项目根目录的 `网关测试.cmd`，按 **7 → 4** 预检 [29 项专项测试](网关专项测试用例.md)，按 **7 → 5** 选优先场景。预检不连接设备。专项使用本机 `gateway.yaml`，第二台 SM02 的地址填在 `ota.SM02.second_mac`，共用第一台的固件链接。实机报告在 `gateway/reports/special/`。

Windows 下双击项目根目录的 **网关测试.cmd**，输入数字后按回车。选 1 查询实机配置，选 2 修改 RSSI 并回读、恢复，选 3 查看其他实机用例，选 4 打开最新实机报告，选 5 打开历史实机报告，选 6 编辑本机配置，选 0 返回或退出。涉及写入、连接外设、升级和重启时，还要输入 1 确认。请等到恢复结果显示后再关窗。

### 新增一条测试

例如要新增“查询并确认 RSSI 为 90”，打开 [config_get.yaml](cases/config_get.yaml)，在文件末尾追加下面这段。编号在所有用例中必须唯一。保存后从首页重新选 3 → 1，按名称选择新用例。它只查询，如果当前 RSSI 不等于 90 就会报告失败。

```yaml
- id: GET-007
  name: 查询并确认 RSSI 为 90
  template: config_get
  assertions:
    - {field: result, op: "==", value: 1}
    - {field: filter_rssi, op: "==", value: 90}
```

修改参数的用例参考 [set.yaml](cases/config/set.yaml)，多步骤用例参考 [examples.yaml](cases/flows/examples.yaml)。菜单按模板和步骤分类。实机菜单只开放支持的操作，含升级步骤的多步骤流程仅保留在离线命令行中。首页选 5 查看实机收发记录，在 Allure 指令步骤中展开完整主题和脱敏报文。

### 命令行（可选）

在项目根目录运行 `gateway/run.py`。默认离线，离线测试使用内存客户端，无需配置服务器。

```powershell
.\.venv\Scripts\python.exe gateway/run.py --list
.\.venv\Scripts\python.exe gateway/run.py --case GET-001
.\.venv\Scripts\python.exe gateway/run.py --case FLOW-001
.\.venv\Scripts\python.exe gateway/run.py
```

四行依次列出用例、模拟单次查询、模拟连续查询、执行全部网关离线回归。按编号精确选择一条，用例名称和文件位置可通过 [YAML 教程](YAML.md) 和 [流程示例](cases/flows/examples.yaml) 查看。

### 实机配置

只在本地 [gateway.yaml](config/gateway.yaml) 填写实机信息。文件缺失时复制 [示例](config/gateway.example.yaml)。不要提交凭据。修改离线样本或模板开头的 MAC 不会改变实机地址。

| 目标 | 填写位置 |
|---|---|
| 网关 | `gateway.usbmac`，当前为 `4851FFFFFF01` |
| MQTT | `mqtt.host` 填主机名或 IP，另填端口和 TLS。账号密码可用环境变量，匿名连接时两项都填空字符串 |
| CONNECT | `gateway.mac` 填 SM02 外设 MAC |
| OTA | `ota.SM02` 或 `ota.SC02` 下的 mac 和 url。组升级、无效设备测试另见 [OTA](OTA.md) |
| RSSI | `effects.strong_mac` 和 `effects.weak_mac` |

**只有加上 `--live` 才连接真实 Broker。** 例如 `.\.venv\Scripts\python.exe gateway/run.py --live --case GET-001` 会实际查询一次。单条和多步骤 YAML 复用同一个执行器，每轮共用一条连接，忽略 mock。通用实机报告位于 `gateway/reports/live/`。专项报告沿用原目录。

| 实机场景 | 在 `gateway/run.py` 后追加的参数 | 影响 |
|---|---|---|
| 连续查询 | `--live --case FLOW-001` | 两次 GET 并比对 |
| SM02 连接或断开 | `--live --case CONNECT-001 --allow-command CONNECT` 或将编号换成 `CONNECT-002` | 前者启动波形，后者断开，单次连接不会自动断开外设 |
| 修改配置 | `--live --case SET-001 --set` | 保存原值、修改并尝试恢复 |
| 重启持久化 | `--live --case EFFECT-004 --set --reboot` | 修改、重启并尝试恢复 |
| 固件升级 | `--live --case OTA-010 --ota` | 实际升级，请先核对固件和设备 |

通用 CONFIG 仅允许本机 GET，含非法 action 或错误网关地址的用例保留为离线测试。含 OTA 的 FLOW 仅限离线。实机 OTA、SET、重启须使用对应专项编号。跳过或 UNVERIFIED 表示未验收，请查看终端和报告。

## 专项说明与原 pytest 命令

## CONFIG 配置生效与重启持久化

查看 [观测与判定说明](EFFECTS.md) 和 [YAML 场景](cases/effects/behavior.yaml)。离线测试使用虚拟时间模拟广播、温湿度上报和网关重启，不向真实设备发送消息。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_effects.py -v -s
```

真实生效测试须指定唯一场景和配置修改开关，重启另需独立开关。实机运行前先读操作说明。

## CONFIG SET 修改、回读和恢复

查看 [CONFIG 专项说明](CONFIG_SET.md) 和 [21 条 YAML 用例](cases/config/set.yaml)。项目根目录运行以下离线命令，加 `-k SET-015` 可只看多字段修改。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_config_set.py -v -s -rs
```

模拟客户端保存配置状态。各用例先查询原值，再下发并核对读回内容。修改过的字段会恢复并再次 GET 确认。报告位于 gateway/reports/config/。

## 第四阶段多步骤与多设备

查看 [多步骤操作说明](FLOWS.md) 和 [8 条流程示例](cases/flows/examples.yaml)。项目根目录离线运行：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_workflow.py -v -s -rs
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_ota.py -k OTA-012 -s -q
```

第一条执行多步骤流程，第二条用一条 OTA 指令升级同类设备组。实机组升级仅能从独立的 OTA 入口显式选择，必须配置本地设备列表。

## 第三阶段 OTA 专项

参见 [OTA 操作说明](OTA.md) 和 [OTA 场景](cases/ota/scenarios.yaml)。在项目根目录运行全部 OTA 离线场景：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_ota.py -v -s -rs
```

加 `-k OTA-010` 可以只看正常升级。实机升级需要单独选择一个场景，操作前请先核对该场景的指令数量。

## 自己编写 YAML 用例

从 [YAML 入门教程](YAML.md) 开始。模板在 [templates.yaml](config/templates.yaml)，已有 6 条 [CONFIG GET 示例](cases/config_get.yaml)。在项目根目录运行以下命令。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_yaml.py -s -q
```

每条 YAML 用例使用独立的内存模拟客户端，便于安全构造缺少关联字段、重复 ID 等异常。真实长连接的共享机制仍由会话级 fixture 提供。YAML 离线报告保存到 `gateway/reports/yaml/`。

## 先看离线进度演示

在仓库根目录执行以下命令。无需配置 Broker 或设备。模拟客户端依次上报下载进度、传输进度和最终结果。演示经过加速，耗时与实际升级无关。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_session.py -k offline_progress_demo -s -q
```

保留 `-s` 可以实时看到输出。去掉 `-k offline_progress_demo` 可一起验证跨用例复用、断线重连、超时和后台采集。

## 离线运行

从仓库根目录使用 PowerShell 和项目虚拟环境。需要 Python 3.10+。pytest 配置会加载项目 utils、bedband/src 和 bedband/.deps。已有依赖齐全时跳过安装。

```powershell
.\.venv\Scripts\python.exe -m pip install -r gateway/requirements.txt
.\.venv\Scripts\python.exe -m pytest -c gateway/pytest.ini gateway/testcases/unit -v
```

也可以在 gateway 目录执行 `..\.venv\Scripts\python.exe -m pytest -q`。请使用独立配置，根目录默认的 HTTP 测试不属于本套件。离线测试使用可控时钟和模拟客户端，样本来自协议示例改写，未使用实机抓包。单元测试的 Allure 结果按运行批次保存在 gateway/reports/allure/。

## 显式启用实机 GET

首次使用时复制配置，已有本地配置请保留。

```powershell
if (-not (Test-Path gateway/config/gateway.yaml)) {
    Copy-Item gateway/config/gateway.example.yaml gateway/config/gateway.yaml
}
```

1. 在本地 YAML 核对测试网关的 usbmac，保留引号。确认端口、TLS、QoS 和超时时间与测试环境相符。
2. 在当前进程配置 MQTT_HOST、MQTT_USERNAME 和 MQTT_PASSWORD，或在本地 YAML 替换环境变量占位符。匿名连接将 username、password 都改为 `""`。本地文件已加入 Git 忽略，勿提交凭据。
3. 确认 Broker 允许订阅响应主题和发布请求主题，再执行下面的命令。

```powershell
.\.venv\Scripts\python.exe -m pytest -c gateway/pytest.ini gateway/testcases/integration --live-config-get -v -s -rs
```

省略开关将跳过测试，不读取本地凭据。连接、订阅、发布确认、GET 响应各默认 10 秒，可分别调整。业务响应和发布确认从本次下发开始计时，二者可以乱序到达。

- 下发主题为 `VS/DOWNLINK/GE/CONFIG/{USBMAC}`，响应主题为 `VS/UPLINK/GE/CONFIG/RSP/{USBMAC}`。MAC 使用 12 位大写十六进制。
- 请求仅包含新生成的 UUIDv4 taskId、usbmac 和 action=get。
- 通过要求精确匹配响应主题、taskId、usbmac，action 为 get 且 result 为整数 1。整数 0 表示业务失败。字符串、浮点、布尔值和缺失字段不能通过。
- 其他配置字段的缺失、类型差异和部分参数范围单独记录。过滤掩码在文档中同时出现字符串和数组，暂标 UNVERIFIED。GET 通过仅说明核心响应符合协议。
- 关联字段缺失、错误、历史 retained 和非法 JSON 无法确认归属，保留诊断并继续等待。无合法响应则 TIMEOUT。已关联的错误 action 或 result 直接 FAIL。

## 执行器约定

实机用例通过 pytest 的会话级 fixture `mqtt_session` 取得同一个 `MqttSession`、配置和终端输出对象。首次 connect 建立连接并启动后台线程，同一 pytest 进程内后续用例复用连接和订阅。测试线程等待、人工操作或用例切换期间，后台仍驱动 Paho 网络循环、心跳、收包及任务超时。整场 pytest 结束或 Ctrl+C 后关闭连接。分别启动两次 pytest 会创建两个会话。

底层 `Executor` 仍可独立同步运行。使用长连接时通过 session 调用接口，不要直接操作底层客户端。共享 CONFIG GET 用 `run_get(session, mac, timeout, shared=True)`，由 fixture 负责关闭。用例前调用 `mark = session.mark()`，结束时将 `session.records(mark)` 交给报告生成器，避免混入之前的用例。

### 等待进度

对多报文任务，发布时设置 `final_match={"msgType": "result"}`。以下示例展示如何等待已经提交的模拟任务。

```python
progress = session.wait_progress(task, "transferPercent", "30%", timeout=60,
                                 where={"msgType": "progress"})
if progress is None:
    print("未观察到指定进度", task.status, task.reason)
final = session.wait_response(task)
```

进度按字段类型和值精确匹配，会查找当前任务已经收到的中间报文，也会等待新报文。若直接从 20% 跳到 40%，不能证明收到了 30%。局部等待超时返回 None，任务继续。任务结束也会唤醒等待者。下载或传输达到 100% 都不能替代最终业务结果。

- publish 接受 dict、原始字符串或 bytes，固定 retain=False。仅对正常 GET 配置地址规范化。自定义负向请求不会自动生成缺失字段或修复 MAC。
- match 为字段路径与期望值的映射，支持点分路径。可显式选择错误响应中存在的字段。final_match 指定最终响应条件，省略时首条匹配报文即为最终响应。task.responses 保存所有已关联消息。
- 每次下发均有独立 internal_id。一个会话内多条请求都能匹配时，保留候选任务并标记 AMBIGUOUS，未完成任务为 UNVERIFIED。避免以重复响应推断成功。
- submitted 代表本地提交。QoS 0 的 SENT 仅代表发送完成，QoS 1/2 的 ACKED 代表 MQTT 发布确认。RECEIVED 表示已收到匹配的最终消息且发布完成，仍需通过协议断言。
- 首次连接失败直接报告错误。建立连接后意外掉线，在途任务记录 ERROR，旧请求不重发。后台默认等待 1 秒后使用新客户端重连，连续失败时等待翻倍，最长 30 秒，直到成功或关闭。逐个确认之前的订阅后才恢复就绪。恢复期间直接发布会被拒绝，不排队。可用 `session.wait_ready(30)` 等待就绪。无法补回掉线期间丢失的消息，MQTT 层仍可能出现重复消息。

## 查看报告与排查

实机入口输出到 gateway/reports/ 下的对应场景目录。report.json 包含请求、任务、耗时（秒）、最终响应和差异，messages.jsonl 每行一条收到的消息。时间戳为 Unix 秒。账号、密码、令牌等敏感字段递归脱敏，无法解析的报文只记录分类、主题、长度等元数据。报告仍有设备地址和网络配置，请按内部测试资料保管。

| 状态 | pytest | 排查建议 |
| --- | --- | --- |
| PASS | passed | 检查 differences 中独立的字段提示 |
| FAIL | failed | 核对 action、result 类型和网关业务结果 |
| TIMEOUT | failed | 查看流水中的 UNMATCHED、INVALID_FIELD、MALFORMED、RETAINED |
| ERROR | failed | 检查 Broker、认证、TLS、SUBACK 和发布确认 |
| BLOCKED | skipped | 检查本地 YAML、MAC 和环境变量 |
| UNVERIFIED | skipped | 检查是否存在无法区分的重复请求 |

## 回归

```powershell
.\.venv\Scripts\python.exe -m pytest -c bedband/pytest.ini bedband/testcases/unit -q
.\.venv\Scripts\python.exe -m pytest tests/test_assertions.py -q
```

床带广播和睡眠同步继续使用原有 bedband 入口。
