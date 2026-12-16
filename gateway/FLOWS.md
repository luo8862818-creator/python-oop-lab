# 第四阶段 · 多步骤、重试与多设备升级

## 离线运行

在项目根目录运行。以下 pytest 命令只使用内存客户端。统一入口 `python gateway/run.py --case FLOW-001` 默认离线，另加 `--live` 会在同一个实机会话里执行两次 GET。含 OTA 的流程仍仅支持离线，真实升级使用专项编号。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_workflow.py -v -s -rs
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_workflow.py -k FLOW-005 -s -q
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_ota.py -k OTA-012 -s -q
```

| 场景 | 验证内容 |
| --- | --- |
| FLOW-001 | 查询两次，提取字符串和整数，比较第二次返回值 |
| FLOW-002 | 两条指令分别发给 SM02 和 SC02，回包交错，观察传输进度与收集窗口 |
| FLOW-003 | 模拟断线，旧任务记录 ERROR，恢复订阅后显式发布新任务，检查没有隐式补发 |
| FLOW-004 | 超时后人工确认，重新查询。默认模拟确认，加 `--flow-manual -s` 可在控制台输入 YES，拒绝或无输入则 BLOCKED |
| FLOW-005 | 一条指令，两台 SC02，一台成功，另一台预期传输失败。场景 PASS，业务结果 MIXED |
| FLOW-006 | 30% 时提取原 taskId 重发。响应无法唯一归属，记录 UNVERIFIED，pytest 显示 skipped |
| FLOW-007 | 第一台成功，第二台传输 100% 但缺少最终结果。验证第二台 TIMEOUT，第一台仍然 PASS |
| FLOW-008 | 按次数串行重复，每次生成新的 taskId 并独立验收 |

## 新增一个用例

在 gateway/cases/flows 下新建 UTF-8 的 my_cases.yaml，复制以下内容。编号须唯一。用 `-k FLOW-009` 筛选。

```yaml
- id: FLOW-009
  name: 查询两次并核对固件版本
  steps:
    - publish: {as: before, template: config_get, mock: success}
    - wait_response: {task: before}
    - extract: {field: before.response.version, as: version}
    - wait: {seconds: 0.05}
    - publish: {as: after, template: config_get, mock: success}
    - wait_response: {task: after}
    - assert:
        - {field: after.response.version, op: "==", value: "${version}"}
```

完整示例见 [examples.yaml](cases/flows/examples.yaml)。一条流程共用一个会话，后台持续监听。每一个步骤按顺序开始，发布后不需要立即等待。出错会停止后续步骤。未等到所有已发布任务的验收步骤不能通过。

| 操作 | 用法 |
| --- | --- |
| publish | 指定唯一任务名 as、template 和 mock，可覆盖 override、delete、match、timeout。config_get 默认断言整数 result=1。SM02、SC02 额外要求 expect，取值见 [OTA 教程](OTA.md) |
| wait_response | 指定 task 等待终报。附带 where 时仅等待指定中间报文，之后仍需另写一次最终等待。中间等待可带 timeout，整个任务超时设在 publish |
| collect_responses | task、seconds。收集从该步骤开始的时间窗口内新收到的候选报文，存入 任务名.collected。该步骤不消费历史记录，也不代替最终验收 |
| extract | 从 任务名.request、progress、response 或 verdict 的字段提取值，用 as 命名。完整占位符保留原类型，拼接到文本时转为字符串。为保护敏感字段，提取基于脱敏视图 |
| assert | 规则列表，字段路径从任务名开始。操作符沿用 [CONFIG 教程](YAML.md) |
| wait | seconds 指定等待秒数，或 ready 指定等待自动重连就绪的最长秒数 |
| manual | prompt 提示人工操作。默认模拟确认，交互模式要求 YES |
| parallel | 发布参数列表，每条有独立名称、编号和超时。接着分别用 wait_response 验收，等待顺序不限定回包顺序 |
| repeat | count 为正整数，publish 指定单条指令。每轮自动展开发布及最终等待，任务名称追加 _1、_2 等。若要在尚未结束时重发同一编号，参见 FLOW-006 |

模拟输入独立于断言。CONFIG 使用 success、rejected 或 silence。OTA 可用 ok、bad_request、download_error、offline_device、interrupted、pause。disconnect 模拟网络断开。mixed 和 partial 用于多设备混合结果和缺少终报。只有预期网络故障或响应超时时才在 wait_response 写 expect_status: ERROR 或 TIMEOUT，建议像 FLOW-003、007 一样继续断言恢复结果。未明确期待的失败会终止流程。

## 一条 OTA 指令内的多 MAC

协议 V1.6 §3.1.9 限定最多 5 个同类设备。单设备仍用 mac。多设备在 [ota.yaml](config/ota.yaml) 的 offline.SC02.macs 中配置 2～5 个不重复的 MAC，命令使用 group: true。组内共用同一个 target、固件 URL、taskId 和截止时间。框架检查 MAC 格式与重复项，设备实际型号要由测试人员核对。实机组升级只从单独的 [OTA 入口](OTA.md) 显式启用，读取本地同型号的 macs，不回退到模拟地址。

同组的回包先检查 Topic、taskId、usbmac，再规范化响应 MAC 分配到每台设备。每台独立检查进度和终报。陌生或非法 MAC 不计入完成数，重复终报不重复计数。缺一台终报就等待到截止时间，已经完成的设备仍保留判定。整体拒绝的空 target 响应会直接结束任务。

默认所有设备使用 expect。可用 device_expect 按 MAC 覆盖，例如 FLOW-005。最终报文按大写无分隔符的 MAC 索引，如 batch.response.4852FF000035.result。详细状态在 batch.verdict.devices.4852FF000035.status。

## 查看报告

gateway/reports/flows/ 每次运行按用例生成 report.html、report.json 和 messages.jsonl。HTML 的步骤记录可展开，包含开始时间、输入、输出、耗时及状态。OTA-012 的报告在 gateway/reports/ota/。离线 PASS 只证明模拟结果符合所写预期。
