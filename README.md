# KeyShot Studio 2025 MCP

Go MCP Server 支持 15 个工具。通过 KeyShot 内置的 Python 调用 lux。无需在 Windows 为桥接安装 Python 或 pip 包。

## 快速开始

1. 若使用解压后的发布包，先看 [Go 与打包](docs/GO_AND_PACKAGING.md)。源码版执行 `make setup` 后使用 .mcp.json 或 .local/mcp-go.json。
2. 同机在 KeyShot 的脚本控制台运行发行包内 bridge/keyshot_bridge.py，源码版先用 `make bridge-script` 生成 `dist/keyshot_bridge.py`。首次运行可创建本机配置，已有配置保留。异机请按 [局域网配对](docs/LAN-HTTP.md) 安装通用桥接脚本。
3. 源码版运行 `make status` 检查 HTTP，再用 `make doctor` 只读查询场景。结束时 `make stop`。Go 发行包直接执行 bin 下的程序并传入 status、doctor 或 stop。
4. [Skill](skills/keyshot-mcp/SKILL.md) 随包提供。打包和跨平台测试见 [Go 与打包](docs/GO_AND_PACKAGING.md)。

**Windows 后台运行**。看到 `Background mode` 后可点脚本控制台右上角的 ×。桥接留在 KeyShot 进程内，退出 KeyShot 后需重新运行脚本。关闭控制台后用 `make doctor` 确认 `dispatchMode` 为 `windows-timer` 且 `sceneRead` 为 `true`。

已经在 Windows 配对过的用户可用 `make bridge-script` 生成 `dist/keyshot_bridge.py`，复制到 Windows 后运行即可升级。通用脚本在 Windows 优先读取已有 `lan.json`，其他情况默认读取 `config.json`，显式设置 `KEYSHOT_MCP_CONFIG` 可覆盖选择。脚本不含密钥。详见[升级与故障处理](docs/LAN-HTTP.md)。

Windows KeyShot 2025.1 已实测关闭脚本控制台后仍能通过 Go MCP 读取场景。长期运行和原生渲染尚未实测。

## 开发验证

- `make check-all` 运行 Go、Python 和协议测试。
- `make windows-test` 使用 pwsh 和内存模拟的防火墙验证安装、重复执行、规则修改、失败回滚与撤销，测试不调用系统防火墙。
- `make package-all` 和 `make verify-packages` 生成并检查当前版本发行包。

## Go 源码版初始化

- Go 1.25+；运行测试另需 Python 3.9+。
- KeyShot Studio 2025，以及启用 Scripting 的许可证。官方将其列为 Pro 功能，并说明内置 Python 为 3.12；桥接必须在 KeyShot 内运行。[Scripting 手册](https://manuals.keyshot.com/kss2025/en-us/manual/scripting.html)
- 在项目目录执行：

```sh
make install
make build
make setup
```

Python 桥接是单文件脚本，只使用 Python 标准库和 KeyShot 自带的 `lux`，**无需 `pip install` 或额外 Python 环境**。任务队列用内置 `list` 数组实现。初始化 MCP 配置后，在 KeyShot 中加载生成的通用脚本即可。

`make setup` 创建 `~/.config/keyshot-mcp/config.json`，生成桥接密钥与可选 HTTP MCP 密钥，并创建默认文件目录 `~/KeyShot-MCP`。已有配置会保留。密钥不会打印；请勿把此配置文件提交到仓库或分享给他人。

配置中的 `allowedRoots` 是允许读取、保存和渲染文件的绝对目录列表。需要使用其他目录时，先创建该目录，再编辑配置并重启桥接。输入文件必须存在，输出文件的父目录必须存在。工具路径均指向 **KeyShot 所在机器**，不接受相对路径。

## 同机启动与连接

1. 在 KeyShot 中打开 **Window → Scripting Console**，通过 Scripts 页加载并运行 `make bridge-script` 生成的 `dist/keyshot_bridge.py`。不要用系统 Python 启动它。
2. 在项目终端执行 `make doctor`，确认桥接可访问。默认监听 `127.0.0.1:47831`。
3. 使用 `make setup` 生成的 `.local/mcp-go.json` 配置普通 MCP 客户端。它通过绝对 Go 二进制路径启动 `dist/go/keyshot-mcp-go`，由客户端管理 stdio 进程。
4. Codex plugin 清单位于 `.codex-plugin/plugin.json`，通过项目根目录的 `.mcp.json` 声明同一 MCP server。把项目目录作为本地插件来源时，应先完成构建与初始化。

`.mcp.json` 和 `.local/mcp-go.json` 包含本机绝对路径；移动项目或更换机器后重新执行 `make setup`。配置文件可通过 `KEYSHOT_MCP_CONFIG` 指定；若自定义位置，KeyShot 进程也必须使用相同环境变量。

默认持续运行，`idleSeconds` 为正整数时启用空闲退出。Windows 默认后台运行。其他系统或显式配置 `"windowsBackground": false` 时使用前台循环，等待期间调用 `lux.sync()`，要保留控制台。耗时的原生操作仍可能影响界面。用另一个终端执行 `make stop` 停止桥接，正在执行的原生操作需要先结束。之后可在 KeyShot 中重新运行脚本。

可选的 Streamable HTTP MCP 由 `make http` 手动启动，默认地址为 `http://127.0.0.1:47832/mcp`，要求 `Authorization: Bearer <mcpToken>`；密钥读取自本机配置，也可用 `MCP_HTTP_TOKEN` 覆盖。仅支持 POST，不接受浏览器 Origin。默认 stdio 不需要此 HTTP 入口。

## 工具

| 工具 | 用途 |
| --- | --- |
| `keyshot_status` | 桥接状态、支持的操作、允许目录及任务数量 |
| `keyshot_get_scene` | 场景信息和有数量上限的节点树 |
| `keyshot_open_scene` | 打开 `.bip` / `.ksp`；默认拒绝丢弃未保存修改 |
| `keyshot_import_model` | 用 KeyShot 导入器将模型添加到当前场景 |
| `keyshot_save_scene` | 保存为指定 `.bip` |
| `keyshot_list_cameras` | 相机名称及当前相机参数 |
| `keyshot_set_camera` | 选择已有相机，调整角度、距离、目标点和焦距 |
| `keyshot_list_materials` | 列出场景或材质库中的材质 |
| `keyshot_apply_material` | 按节点 ID 赋予指定名称的材质 |
| `keyshot_set_visibility` | 显示或隐藏节点 |
| `keyshot_get_environment` | 环境名称、亮度、旋转和背景色 |
| `keyshot_set_environment` | 选择已有环境，调整 HDRI、亮度、旋转和背景色 |
| `keyshot_render_image` | 提交图像渲染，立即返回任务 ID |
| `keyshot_get_job` | 查询任务状态、结果或错误 |
| `keyshot_cancel_job` | 取消尚未执行的任务 |

推荐先调用 `keyshot_status`、`keyshot_get_scene`，再查询材质或相机名称并修改。打开或导入后应重新获取节点 ID；组节点的材质和可见性操作会影响后代。相机的 `save=true` 只保存场景内的相机设置，不会保存 BIP 文件。

渲染默认 1920×1080、64 samples，允许尺寸 16–8192、samples 1–4096。输出扩展名支持 `.png`、`.jpg`、`.jpeg`、`.exr`、`.tif`、`.tiff`、`.psd`，实际编码仍取决于 KeyShot。保存或渲染到已存在文件需要显式设置 `overwrite=true`。

所有原生操作串行执行。渲染返回 `queued` 只表示已提交，必须查询到 `succeeded` 才表示桥接确认输出文件存在且非空。渲染使用执行时的当前场景，没有独立场景快照。只有排队中的任务能够取消；运行中的原生操作不能由该插件中断。任务保存在桥接内存中，MCP server 重启不丢失，桥接重启会丢失，完成记录有数量上限。

非渲染操作默认等待最多 30 秒。Go 客户端对临时网络故障自动重试，单次 HTTP 请求最多尝试 4 次，退避间隔为 250、500、1000 毫秒。提交任务仅在连接建立前失败时自动重试，任务已提交后继续查询原任务 ID。超时会尝试取消尚未执行的任务；已运行任务可能继续完成。提交响应丢失时先检查任务或场景，避免重复修改。

## 原生错误诊断

普通 MCP 操作失败时会返回 `error` 与 `job`，后者包含任务 ID、原生操作名、状态、`errorType` 和 `errorTrace`。渲染通过 `keyshot_get_job` 查询同样的字段。相机、材质、可见性、环境等修改会回读可验证的目标值；模型导入比较导入前后几何数量及节点，保存和渲染会检查新文件。

`diagnostics.nativeLogLines` 提供任务开始后 KeyShot 日志新增的错误或警告行（最多 12 条），`diagnostics.possibleDialogs` 提供 Windows 慢任务期间可读取的疑似对话框标题、窗口类别和原生静态文本。`keyshot_status` 也能显示活动任务诊断和停滞时发现的疑似弹窗。日志与弹窗是诊断证据，原生 API 成功或失败仍依据返回值、异常与结果验证判断。

日志使用 [KeyShot 官方 AppData 路径](https://support.keyshot.com/en/knowledge-base/keyshot-file-paths)，无需新增 Python 依赖或工具。自定义界面控件、未启用的日志和整个 KeyShot 进程崩溃可能缺少详细错误；此时结合本机 `.status.json` 心跳与 KeyShot 日志定位。错误后的场景可能已部分修改，应先查任务和场景再决定是否重试。

### GPU 故障与崩溃记录

`keyshot_get_scene` 会在 API 支持时返回 `renderEngine`，渲染任务的 `context` 保留引擎、几何计数和渲染参数。纯 NURBS 且无三角网格的 GPU 渲染会在原生调用前报错。`diagnostics.nativeFindings` 提供 GPU 显存、CUDA/OptiX、OpenGL 上下文、驱动重置等原始错误证据。

原生任务开始前写入同配置目录的 `config.job.json` 或 `lan.job.json`，任务完成后更新。上次会话未确认的任务会在桥接重启时保留到 `.interrupted.json`。MCP 失联时返回此前观察的状态及任务；同机连接还能读取本地记录。无法单凭网络超时确定是否崩溃。

Windows 上，即使 KeyShot 已退出或桥接端口不可访问，也可在配对包解压目录运行新版管理脚本（默认收集过去 60 分钟的事件）：

```powershell
.\keyshot.ps1 crash
```

报告保存在 `%USERPROFILE%\.config\keyshot-mcp\last-crash-report.json`。可指定 `-LookbackMinutes 120`。报告包含任务记录、心跳、进程状态、官方日志尾部、Windows 应用崩溃/显示驱动事件和 Crashpad 转储元数据。收集过程使用本机文件和系统事件，不需要额外端口。

## 边界与检查

桥接仅暴露固定操作，不提供任意 Python 执行。默认组件通信走本机回环地址，项目本身不上传场景或图像；MCP 客户端如何处理工具返回的数据取决于其自身配置。

`allowedRoots` 检查传入路径及解析符号链接后的目标，**不是 KeyShot 的文件系统沙箱**。BIP/KSP 引用的外部资源、KSP 原生解包路径以及 KeyShot 导入器的其他文件访问仍由 KeyShot 管理。请只打开可信场景与资源。

```sh
make check        # Go 编译、协议集成测试和 Python 桥接测试
make bridge-test  # 禁用 site-packages 验证 Python 桥接，无需第三方包
make doctor       # 检查正在运行的桥接
make bridge-stop  # 请求停止桥接
make help         # 查看常用命令
```

故障排查：连接失败时先确认脚本仍在 KeyShot 中运行、双方配置位置一致且端口没有冲突；路径被拒绝时检查 `allowedRoots` 和文件所在机器；队列已满时等待已有任务完成。架构及任务状态说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。
