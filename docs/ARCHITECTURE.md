# 架构与运行约束

```text
MCP 客户端 / Codex plugin
  │ stdio（默认）或带 Bearer 认证的 Streamable HTTP
  ▼
Go MCP server
  │ 本机或可信局域网 HTTP + 独立的桥接 Bearer 密钥
  ▼
KeyShot Python 桥接：HTTP 工作线程 → 内存任务队列
  │ 运行 bridge/keyshot_bridge.py 的脚本线程串行消费
  ▼
KeyShot Studio 2025 lux API → 场景与本机输出文件
```

`go-server/internal/server/server.go` 注册 15 个 MCP 工具并校验输入。`go-server/internal/bridge/client.go` 提交任务、轮询状态和处理等待超时。`go-server/cmd/keyshot-mcp/main.go` 默认启动 stdio；传入 `--http` 时使用 `go-server/internal/server/http.go`，默认监听 `127.0.0.1:47832/mcp`，采用无会话、仅 POST 的 Streamable HTTP。HTTP MCP 使用 `mcpToken`，桥接使用 `token`，两者由 `make setup` 分别生成。

`bridge/keyshot_bridge.py` 只依赖 Python 标准库及 KeyShot 内置 `lux`，无需通过 pip 安装任何第三方包，也无需另装 Python 环境。HTTP 服务、线程同步、JSON 和文件处理均使用标准库；任务队列使用内置 `list` 数组。HTTP 工作线程处理认证、入队和状态查询；`Dispatcher` 限制原生 API 调用只能发生在创建它的脚本线程。此约束避免主动从 HTTP 工作线程调用 `lux`，但不构成已验证的 KeyShot 线程兼容性结论。

## Windows 控制台与后台会话

Windows 默认在启动脚本的界面线程通过标准库 `ctypes` 调用 [SetTimer](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-settimer)，不绑定控制台窗口。启动完成即返回，让 KeyShot 自己处理界面消息。定时器每 50 毫秒尝试取出一个任务，队列为空立即返回。导入或渲染弹窗触发嵌套消息时跳过重入。原生调用仍可能阻塞界面。`/health` 返回 `dispatchMode` 和 `timerTicks`，确认脚本线程实际工作需调用 `get_scene`。

定时器对象由 Python 解释器持有，重复启动复用同一个回调。停止时移除定时器并解除会话引用，忽略旧消息。[KillTimer](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-killtimer) 不会清除已投递的消息，因此按 [ctypes 回调要求](https://docs.python.org/3.12/library/ctypes.html#callback-functions) 保留回调引用直到解释器退出。发行包和局域网安装包使用同一个独立命名空间的单文件脚本，避免依赖控制台保留变量。Windows 优先读取已有 lan.json，否则读取 config.json，显式配置路径优先。

Windows 定时器注册失败时释放监听端口并报告错误。手动配置 `"windowsBackground": false` 或使用其他系统时保留前台循环，依靠 [lux.sync()](https://media.keyshot.com/scripting/doc/2025.3/lux.html) 同步事件。前台需要保持脚本控制台打开。

## 任务生命周期

入队使用 `list.append()`，出队使用 `list.pop(0)`，按先进先出顺序执行。取消任务时从数组中移除对应记录。队列操作由标准库 `threading.Lock` 和 `threading.Condition` 同步；默认容量仅 16，数组前移的开销有界，无需额外队列组件。

任务状态从 `queued` 进入 `running`，最终为 `succeeded` 或 `failed`；只有 `queued` 可以转为 `cancelled`。默认排队容量为 16，完成历史保留约 128 条。取消排队任务会立即移除队列记录并释放容量，取消状态仍保留在历史中。所有场景操作及读取均按入队顺序处理，健康检查和任务查询由 HTTP 工作线程直接读取桥接状态。原生渲染可能阻塞内置 Python 或持有 GIL；实际渲染期间这些查询能否及时响应，尚未经过真实 KeyShot 验证。

普通 MCP 工具提交后轮询，默认等待 30 秒，可用 `requestTimeoutMs` 或 `KEYSHOT_REQUEST_TIMEOUT_MS` 设置 1–300 秒。等待超时会尝试取消任务并在错误中返回任务 ID 和状态。原生调用已经开始时不能取消，错误或超时也不提供场景回滚。客户端应查询任务和场景后再决定是否重试。

Go 客户端对连接超时、临时网络连接失败和安全查询的响应中断自动重试，最多 4 次尝试，每次 HTTP 超时 5 秒，退避 250、500、1000 毫秒。轮询受任务等待期限约束。POST 只在确认尚未建立连接时重试，连接建立后响应丢失则保留未知结果提示。HTTP 认证、参数和业务错误直接返回。

`keyshot_render_image` 不等待渲染，直接返回任务。桥接设置前台同步渲染，禁止加入 KeyShot 自身渲染队列；先写入目标目录中的临时文件，确认原生调用未返回失败且新文件非空后，再发布到目标路径。这样不会把已有图像误当作本次渲染结果。成功结果包含输出路径、字节数和尺寸，不包含图像数据。排队任务不会冻结场景，渲染对象是执行时的场景。

`make bridge-stop` 调用桥接 `/shutdown`，停止接收新任务并取消排队任务。HTTP 工作线程自行释放监听端口。已开始的原生操作返回后才结束调度。MCP server 与桥接生命周期独立，关闭 MCP 客户端不会自动停止桥接。

## 配置、路径与认证

`make setup` 保留已有 `~/.config/keyshot-mcp/config.json`，并生成 `.mcp.json` 与 `.local/mcp-go.json`。后两者仅保存本机启动路径及配置路径；秘密保存在用户配置中，生成时不会输出密钥。POSIX 系统中新配置目录使用 `0700`，文件使用 `0600`。自定义 `KEYSHOT_MCP_CONFIG` 时，MCP server 和 KeyShot 脚本需要读到同一份配置。

桥接默认绑定 `127.0.0.1`，默认端口 `47831`。可选 [局域网模式](LAN-HTTP.md) 绑定单一私有 IPv4 并核对来源。所有请求需要桥接 Bearer 密钥；带浏览器 Origin 的请求被拒绝，请求体最大 64 KiB。HTTP MCP 同样拒绝浏览器 Origin 并要求自己的 Bearer 密钥。默认使用本机连接，无需 HTTP MCP 即可通过 stdio 工作。

`FilePolicy` 要求路径为 KeyShot 主机上的绝对路径，并检查解析符号链接后的结果处于某个 `allowedRoots` 内。默认根目录为 `~/KeyShot-MCP`。输出父目录必须已存在，已有输出必须显式允许覆盖；场景打开操作默认保护未保存修改。

该策略仅约束工具显式传入的文件路径，不能隔离 KeyShot 自身。KSP 原生解包、场景引用的纹理或其他外部资产、导入器的附带访问不受此路径检查完整约束。桥接没有 `eval`、任意脚本执行或文件上传接口。

## 验证范围

Go SDK 集成测试通过模拟桥接验证 stdio、HTTP MCP 传输和任务处理；Python 测试使用模拟 `lux` 验证调度、输入检查、路径策略和原生 API 调用参数。运行 `make check` 执行构建与这些测试。

目标 API 依据 [KeyShot 2025.3 `lux` 文档](https://media.keyshot.com/scripting/doc/2025.3/lux.html)。启动方式及 Scripting 许可要求参考 [KeyShot Studio 2025 手册](https://manuals.keyshot.com/kss2025/en-us/manual/scripting.html)。

Windows KeyShot 2025.1 局域网实测中，关闭脚本控制台后，`windows-timer` 仍在运行，Go MCP 成功读取当前空场景。此次没有修改场景或停止桥接。长时间运行、原生渲染和渲染中停止仍需单独验证。
