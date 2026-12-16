# 自己写第一条 CONFIG GET 离线用例

默认离线。用 `python gateway/run.py --case GET-001` 运行一条，用 `--list` 查编号。加 `--live` 才会使用本地配置下发真实指令，详见 [统一入口](README.md)。

新增指令可参考 [CONNECT 用例](cases/connect.yaml) 和 [模板](config/templates.yaml)。模板定义 topic、response_topic、payload、match、timeout。实机使用本地 usbmac 和 mac，自动生成 taskId。match 从请求取值，按同名响应字段匹配。若有进度消息，在用例或 publish 中加入 `final_match: {msgType: result}` 等协议规定的终报条件。自定义指令至少写一条明确的响应相等断言。离线可用 mock 映射提供模拟终报，实机忽略 mock。

实机自定义指令须显式传 `--allow-command 指令名`，下行主题使用 `VS/DOWNLINK/GE/指令名/${usbmac}`，上行使用本机 GE 主题。先核对指令的实际影响。CONFIG SET、OTA、重启使用专项入口。

## 1. 先跑一条已有用例

在 PyCharm 的 Terminal 中确认当前目录是 `D:\python_project\python-oop-lab`。复制执行：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_yaml.py -k GET-004 -s -q
```

打开 [config_get.yaml](cases/config_get.yaml)，找到 GET-004。它使用 [templates.yaml](config/templates.yaml) 的 config_get 模板。模板默认 action 为字符串 "get"，每条用例自动生成一个 UUIDv4 作为 taskId。GET-004 将 action 改成整数 123，选择 rejected 响应，断言请求确实发出了整数，并检查 response 的 result 等于整数 0。

控制台显示 PASS 表示模拟结果符合预期。报告中的 business 为 FAILED 表示模拟网关拒绝了请求。两者可以同时成立。

## 2. 自己增加一条

在 `gateway/cases/` 里新建 `my_get.yaml`，按下面内容保存为 UTF-8。文件名要以小写 .yaml 结尾，用空格缩进，保持各条用例最前面的短横线左对齐。

```yaml
- id: GET-007
  name: action 传入数组时应收到拒绝响应
  template: config_get
  timeout: 3
  override:
    action: ["get"]
  mock: rejected
  assertions:
    - {field: request.action, op: type, value: list}
    - {field: request.action, op: "==", value: ["get"]}
    - {field: result, op: "==", value: 0}
```

只运行刚写的这一条：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -c gateway/pytest.ini gateway/testcases/unit/case_yaml.py -k GET-007 -s -q
```

把最后一行的 `value: 0` 临时改成 `value: "0"` 再运行。此时应该失败，因为 CONFIG 的 result 必须是整数，字符串 "0" 不相等。练习后改回整数 0。去掉命令中的 `-k GET-007` 可以运行全部 YAML 用例。

## 3. 修改请求

以下片段写在一条用例内部，和 template 同级。通常只写需要改变的字段。原始模板不会被改写。

| 想构造的报文 | YAML 写法 |
| --- | --- |
| 错误字符串 | `override: {action: "GET"}` |
| 空字符串 | `override: {action: ""}` |
| 整数 | `override: {action: 123}` |
| 字符串数字 | `override: {action: "123"}` |
| 布尔值 | `override: {action: false}` |
| 空值，键仍存在 | `override: {action: null}` |
| 数组 | `override: {action: ["get"]}` |
| 对象 | `override: {action: {mode: "get"}}` |
| 完全删除字段 | `delete: [action]` |
| 同时改两个字段 | `override: {action: 123, usbmac: "BAD"}` |

override 可以增加字段或替换整个值。点分路径如 `options.mode` 可修改已有对象的子字段，父对象必须存在。delete 支持多个点分路径，不支持数组下标。不可同时覆盖和删除同一字段。删除不存在的字段、重复键、重复 ID 会报错。

模板变量 `${usbmac}` 取自 templates.yaml 顶部，作为 Topic 的网关路由地址。覆盖请求里的 usbmac 不会改变 Topic。`${taskId}` 默认每条用例生成一次，断言可引用覆盖后的字符串 taskId。MAC、版本号和数字外观的字符串都建议加双引号。

## 4. 缺少 taskId 怎么匹配

模板的 match 默认要求 taskId 和 usbmac 同时一致。删除了 taskId 后，要显式选择仍可靠的关联字段。下面是一条完整用例，可以追加到 my_get.yaml。

```yaml
- id: GET-008
  name: 删除 taskId
  template: config_get
  delete: [taskId]
  match: [usbmac]
  mock: rejected
  assertions:
    - {field: request.taskId, op: exists, value: false}
    - {field: result, op: "==", value: 0}
```

如果传入非法 usbmac，保留 taskId 并设置 `match: [taskId]`，可以参考 GET-005。match 从修改后的请求中读取字段，至少保留一个；Topic 还会独立匹配。匹配决定哪些报文属于该任务，断言决定收到这些报文后测试是否通过。

## 5. 模拟响应与断言

mock 独立指定测试输入，断言不会反过来修改模拟数据。以下 CONFIG 模拟响应使用 CONFIG/RSP 主题。

| mock | 收到的模拟报文 |
| --- | --- |
| success | 基于 [成功样本](fixtures/mqtt_samples/config_get.json)，result 为整数 1 |
| rejected | action 为 get，result 为整数 0，携带路由 usbmac。有 taskId 时原样回传 |
| silence | 不响应，触发 TIMEOUT 和 pytest 失败，用于验证超时处理 |

成功样本也按请求回传 taskId。样本、拒绝报文和延迟均为模拟条件。即使将合法请求配成 rejected，也只说明该模拟输入下的断言行为。真实设备是否拒绝某个参数、是否回传特定字段，需另做实机验证。

field 默认读取响应，可以写 `result`、`response.result` 或 `wifi_server.ssid`。加 `request.` 前缀读取最终请求。多条断言必须全部通过。CONFIG 用例要写明 result 等于 0 或 1，否则在其他检查通过时标记 UNVERIFIED。成功响应仍需匹配 taskId、usbmac、action=get 和整数 result。

| op | 示例 | 意义 |
| --- | --- | --- |
| "=="、"!=" | `{field: result, op: "==", value: 1}` | 严格比较，true 与 1 不相等 |
| type | `{field: model, op: type, value: str}` | str、int、float、bool、list、dict 或 "null" |
| exists | `{field: request.action, op: exists, value: false}` | 区分字段缺失和字段值为 null |
| not_empty | `{field: version, op: not_empty}` | 无需 value |
| ">"、"<" | `{field: filter_rssi, op: ">", value: 0}` | 数值比较 |
| contains | `{field: model, op: contains, value: "GE"}` | 包含子串、列表元素或对象键 |
| length | `{field: sm02_filter_mask, op: length, value: 1}` | 列表长度 |

## 6. 查看报告

每条用例结束后终端会打印独立目录。打开其中的 report.html 查看请求、响应、逐项断言和失败原因。report.json 保存结构化结果，messages.jsonl 保存脱敏后的收包流水。模拟时间为 0 秒是正常现象，不能用来判断真实设备性能。

如果出现收集错误，先查看提示的 YAML 文件名和出错位置。pytest 会先读取所有文件，再应用 -k 筛选。若出现 TIMEOUT，检查请求和响应 Topic、match 以及是否选择了 silence。请勿在用例文件里写入真实密码。
