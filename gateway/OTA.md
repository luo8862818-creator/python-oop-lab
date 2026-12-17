# OTA 专项测试 · 协议 V1.6 §3.1.9、§3.1.10

## 先看离线结果

在项目根目录的 PowerShell 运行。第一条只看正常升级，第二条跑完所有场景及协议反例。无需 Broker，模拟客户端不会下载固件。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_ota.py -k OTA-010 -s -q
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_ota.py gateway/testcases/unit/case_ota_protocol.py -v -rs
```

打开 [场景 YAML](cases/ota/scenarios.yaml) 和 [模板](config/ota.yaml)。设备与地址的 offline 段只在内存模拟时使用。每个场景独立建立会话，同场景的多条指令复用连接。离线最多等待 3 秒。模拟耗时不能用来验收设备性能。

### 下载到 100% 后怎么办

**重复升级 O01 / OTA-005** 同时跟踪两个不同的 taskId。终端和 HTML 时间线显示本机收到报文的北京时间，精确到毫秒。与 MQTTX 对比时先核对 taskId 和进度；两个客户端的收包时间可能略有差异。“本地观察”是脚本提示，不是网关回包。

一条任务先返回 result，另一条没有独立终报时，默认连续 60 秒无新进度才结束观察（本机 `ota.repeat_quiet_seconds`），仍受单条任务总时限约束。两条任务的有效新进度都会重新计时。实机传输时若 target 变为 GE，任务号、网关和外设 MAC 一致的进度也会续时，型号异常仍在报告中标出。重复百分比不续时。

若同一任务在终报后继续上报进度并再次返回型号和地址匹配的 result，结束观察并记录 UNVERIFIED。不会把该结果分给另一任务，也不会自动重发。脚本结束观察时设备可能还在升级，请先核实实际版本和连接状态。

下载完成后仍需等待外设传输和最终 result。等待中每 15 秒显示阶段与剩余时间。以下为脚本单条观测上限，不代表固件性能要求。两个菜单共用相同设置。

|场景|当前上限|设置|
|---|---|---|
|OTA-002、003、003-ID、专项 O10 的参数拒绝|10 秒|本机 response_timeout_seconds|
|OTA-001、009 和 O03a/b 的不存在设备步骤|120 秒|本机 ota.absent_timeout_seconds|
|正常升级及其他长任务|600 秒|模板 timeout|

缺 taskId 的回包不能证明是哪条指令的结果。异常参数却出现下载进度时要先核查设备版本与网关日志。等待结束、关闭窗口或 Ctrl+C 都不能取消网关端已经启动的任务。单设备下载阶段可按 taskId、usbmac、target 关联未带 mac 的进度；最终成功仍要求外设地址和完整进度。

| 用例 | 最多下发次数 | 行为与验收 |
| --- | ---: | --- |
| OTA-001 | 1 | 预先确认不存在的 SM02 地址。下载完成后收到设备侧失败，排除下载地址本身故障 |
| OTA-002 | 3 | MAC 过短、过长、含非十六进制字符。预期指令错误 |
| OTA-003 | 8 | 依次删除 target、device、url、uuid_type、三个 UUID 和 usbmac |
| OTA-003-ID | 1 | 删除 taskId 后仅按主题与 usbmac 关联。归属不明确，保留记录待确认 |
| OTA-004 | 2 | 传输到 30% 时重复同一 taskId。完全相同的响应无法分配给两条请求 |
| OTA-005 | 2 | 同一设备传输到 30% 时用新 taskId 重发，分别观察原任务和新任务 |
| OTA-006 | 2 | SM02 与 SC02 各一条独立任务，连续下发后分别等待，离线交错回包 |
| OTA-007 | 2 | 先用 .invalid 域名模拟下载失败，再使用配置地址重试同设备 |
| OTA-008 | 2 | 传输到 30% 时中断，收到传输失败结果后恢复设备，再发起新任务 |
| OTA-009 | 2 | 不存在的 SM02 失败后，测试 SC02 能否正常升级 |
| OTA-010 | 1 | SM02 正常升级，两个进度均达到 100% 且最终返回字符串 "1" |
| OTA-012 | 1 | 单条 SC02 指令包含 2～5 个 MAC，共享 taskId，按设备分别验收 |

OTA-003-ID、004、005 的预期模拟结果是 UNVERIFIED，pytest 显示 skipped。它们确实会执行并记录报文。协议没有定义重复指令该拒绝、排队还是合并，无法唯一关联时也不能将一次成功计为两次。明确的异常、超时仍单独记录。顺序用例中前置结果不符合预期就停止，重复和中断用例若错过触发值不会事后补发。

## 如何修改 YAML

例如在 scenarios.yaml 最后追加一个独立的 SC02 成功场景，使用唯一编号。保存后将上方第一条命令的筛选值改成 OTA-011。

```yaml
- id: OTA-011
  name: SC02 正常升级
  commands:
    - template: SC02
      timeout: 600
      mock: ok
      expect: success
      assertions:
        - {field: target, op: "==", value: "SC02"}
        - {field: result, op: "==", value: "1"}
```

- commands 默认依次运行。flow 可选 sequence、parallel、repeat、interrupt。后两种需要两条指令和精确的 transferPercent 触发值 trigger。reuse_task_id 只用于 repeat 第二条。
- override、delete、match、assertions 的写法见 [YAML 教程](YAML.md)。MAC 位于请求的 device 数组，修改时请覆盖整个数组，例如 `override: {device: [{mac: "ZZ-12"}]}`。异常请求不会自动修复。组升级使用 `group: true` 和独立的 macs 列表，详见 [多设备流程](FLOWS.md)。
- mock 决定离线输入。ok 表示完整成功，bad_request 表示参数错误，offline_device 表示设备无法传输，download_error 表示下载失败，pause 和 interrupted 专供重复和中断场景。实机不使用 mock。
- expect 独立控制验收，支持 success、rejected、device_failure、download_failure、transfer_failure、observe。assertions 对最终报文追加检查。OTA 的 result 必须为字符串，写成整数会失败。
- 网关路由使用大写 USBMAC。响应 mac 可以是小写或带冒号，比较时规范化，原始值留在报告中。请求示例使用 device 数组和 uuid_type 字符串 "02"/"01"，与字段表的 string/int 有出入，本实现采用示例格式。实机前核对网关固件。
- 下载失败不要求 transferPercent。传输阶段要求 downloadPercent 为 "100%"。百分比必须是 0% 到 100% 的整十字符串。失败时检查与最后收到的进度一致。参数错误按示例允许 target 为空、没有设备 MAC 和进度。最终成功必须同时满足 msgType=result、result="1"、下载和传输均为 "100%"。只收到进度即使为 100% 也会超时。此处只验证协议结果，没有独立读取设备实际版本。

## 实机入口（会实际升级）

默认禁用。不要把实机开关加入 pytest.ini 或全局环境变量。实机入口与离线入口分开，必须同时提供 --live-ota 和一个明确的 --ota-case 编号。空编号、未知编号、重复选择、并行 worker 均不允许发送。一次选择的是一整个场景，可能下发多条指令。只支持 SM02、SC02，不升级网关自身。

1. 在本地 gateway/config/gateway.yaml 中按 [示例配置](config/gateway.example.yaml) 填写 MQTT 和 gateway.usbmac。已有文件只需补充 ota 段。按用例填 ota.SM02.mac、ota.SM02.url、ota.SC02.mac、ota.SC02.url；OTA-001 和 OTA-009 还要填已确认不在现场的 ota.absent_mac。禁止把真实凭据写入提交的模板。
2. 核对设备、固件兼容性、服务 UUID、测试环境及恢复条件。OTA-012 仅使用本地 ota.SC02.macs 和 ota.SC02.url，需单独列出 2～5 个已确认属于 SC02 的 MAC，不能只填单设备 mac。一次下发会影响列表内全部设备。选择 OTA-008 时需守在终端并加 -s，先按现场方案中断外设传输，再输入 YES。确认收到失败结果并恢复设备后第二次输入 YES，才会再下发。不确认则停止。
3. 以下示例将对已配置的 SM02 **实际下发一次升级**，仅在准备好后使用。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/integration/case_live_ota.py --live-ota --ota-case OTA-010 -s -v -rs
```

意外断线时在途任务记录网络异常。会话重连只恢复订阅，不会自动重发升级。Ctrl+C 停止脚本不能撤销已提交的升级，重试前请确认实际设备状态。实机测试没有自动重试策略。

## 报告

每条场景在 gateway/reports/ota/ 下生成带时间的独立目录。report.html 查看结果和逐项检查，report.json 查看 attempts、任务及请求响应，messages.jsonl 查看逐条进度、候选响应和时间戳。报告标题标明离线模拟，实机报告 mode 为 LIVE。请按内部资料保管设备地址和固件路径。
