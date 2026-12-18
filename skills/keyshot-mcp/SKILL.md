---
name: keyshot-mcp
description: 安装、配对和诊断 KeyShot Studio 2025 的 MCP 桥接，使用 Go MCP Server 读取和编辑场景、材质、相机及渲染任务，适用于本机或可信局域网中的 Windows KeyShot。
---

# KeyShot MCP

## 安装与连接

先从用户描述和现有配置判断客户端与 KeyShot 是否同机。缺少这个信息时先询问。确认 KeyShot 版本、系统、目标 CPU，按运行 MCP 服务的机器选择发行包。使用本技能随附的项目或插件根目录（本文件上两级）。

| 发行包后缀 | 目标平台 |
| --- | --- |
| darwin-arm64 | macOS Apple Silicon（M 系列） |
| darwin-amd64 | macOS Intel |
| windows-amd64 | Windows Intel/AMD 64 位 |
| linux-amd64 | Linux Intel/AMD 64 位控制端 |
| linux-arm64 | Linux ARM64 控制端 |

- 解压版在包根目录运行 `sh ./scripts/setup.sh`（macOS/Linux）或 `scripts\setup.cmd`（Windows）。源码版执行 `make setup`。初始化后使用生成的 `.mcp.json` 注册 MCP。默认用户配置为 `~/.config/keyshot-mcp/config.json`，保留现有配置，不回显 token。
- 同机在 KeyShot 脚本控制台运行发行包的 bridge/keyshot_bridge.py，源码版先执行 make bridge-script 生成 dist/keyshot_bridge.py。系统 Python 不能加载 KeyShot 的 lux。
- 异机先确认可信私网、目标 IPv4 和来源网卡。在包根目录运行 `python3 scripts/lan-http.py pack --host <Windows IPv4>`，需要时附加 `--client`、`--port`、`--idle`、`--output`，默认生成 `.local/KeyShot-LAN.zip`，端口 47831，空闲退出关闭。私有包仅交付给目标用户。Windows 解压后在 PowerShell 执行 `.\keyshot.ps1 install`（或菜单 1），再在 KeyShot 中运行安装提示中的 keyshot_bridge.py。Windows 优先读取已有 lan.json，否则使用 config.json；KEYSHOT_MCP_CONFIG 可显式覆盖。
- 局域网包生成后，在 Windows 启动桥接，控制端运行 `python3 scripts/lan-http.py connect --host <Windows IPv4>`，认证成功后保存目标地址。防火墙放行与修复需在确认具体规则后通过管理员 PowerShell 执行 keyshot.ps1 对应模式。
- 优先调用 keyshot_status，再用 keyshot_get_scene 限制一个节点验证脚本线程。工具列表缺失时检查注册和客户端重新加载情况，必要时使用 Go doctor。CLI 成功仅证明独立客户端可连接。

## 排障

检查脚本输出、监听 IP、空闲退出、来源 IP 和认证。401 检查配对，超时先执行 keyshot.ps1 diagnose 核对网络类型和阻止规则。仅在授权下执行防火墙变更。失败后读回实际规则，不凭输出末行判断，不关闭整个防火墙。窗口无响应先用 keyshot.ps1 stop 或客户端 stop，避免丢失未保存场景。

- 新版客户端自动重试临时连接失败和任务查询超时，单次请求最多尝试 4 次。提交请求在建立连接前失败时可重试；若响应丢失或已返回任务 ID，优先查询已有任务，避免重复导入、修改或渲染。连续超时后根据本机心跳和 TCP 连接情况定位故障。

- 新版桥接状态包含 `dispatchState`、`dispatchAgeSeconds`、`activeJob` 和 `stopReason`。HTTP 正常且 dispatchState=stalled 表示没有正在运行的任务，但界面调度已至少 5 秒未推进。dispatchState=busy 表示存在原生操作，长时间渲染时可能出现。空闲且定时消息停滞时，在可响应的 KeyShot 界面重新运行新版脚本，可重新注册定时器并保留任务队列。
- HTTP 失联时检查 KeyShot 主机的 `%USERPROFILE%\.config\keyshot-mcp\lan.status.json`（同机配置使用 config.status.json），比较 updatedAt、timerTicks 和 activeJob。心跳文件也停止更新时，检查进程是否存活以及原生渲染或图形上下文是否卡住。若整个进程无法执行 Python，需先恢复 KeyShot；保留场景并在恢复后验证连接和任务状态。

## 场景操作

先记录当前场景、未保存状态和节点 ID。文件使用 KeyShot 主机 allowedRoots 内的绝对路径。跨机文件需先确认目标端可见，工具不会自动传输。需要替换未保存场景或覆盖输出时先确认授权。编辑后读回结果。渲染返回任务 ID 后用 keyshot_get_job 观察终态，确认输出路径和字节数。请求超时先查任务和现场，避免重复导入或渲染。长任务在原生调用返回前可能无法停止。

## GPU 渲染与 Rhino 模型交付

- 先确认目标渲染模式。KeyShot Studio 2025 的 GPU 渲染使用三角网格，纯 NURBS 对象可能不可见或触发 Geometry NURBS is not supported 错误。CPU 模式可继续使用精确曲面。参见 [KeyShot 官方 NURBS 排障说明](https://support.keyshot.com/en/knowledge-base/resolving-geometry-nurbs-is-not-supported-for-object-in-keyshot)。
- 从 Rhino 交付 GPU 渲染模型时，保留原始 CAD 文件，在独立渲染副本中按零件生成高精度三角网格。保留单位、比例、装配位置、零件编号、物体颜色和渲染材质，检查曲线轮廓、法线、网格有效性及实体闭合性。可使用经验证的网格 3DM 或其他 KeyShot 支持的网格格式。使用 CAD 文件导入时可关闭 Import NURBS 选项。已导入的曲面可使用 KeyShot 的 Re-Tessellate 转换为网格。
- 导入后、切换 GPU 模式前以及正式 GPU 渲染前，读取 `keyshot_get_scene` 的 info.triangles、info.nurbs、info.objects 和树节点，核对预期零件与网格。有 NURBS 且 triangles=0 时，先完成网格转换再切换 GPU。对于混合几何场景，整体三角形计数大于零仍需检查每个参与渲染的零件，确保其几何与 GPU 模式兼容。导入后检查实际姿态、落地和材质。确认几何兼容后，用小尺寸 GPU 预览确认无缺件、破面或明显多边形棱角，再提交正式输出。
- 切换 CPU/GPU 模式后，如果发生模型报错、窗口卡顿或 MCP 超时，先检查 KeyShot 显示的具体错误和场景几何类型。脚本桥接在 KeyShot 进程内部，Windows 后台模式依赖 GUI 线程的定时消息处理，原生渲染或图形上下文异常可能使任务停滞甚至 HTTP 响应超时。不能仅凭超时认定脚本已退出。
- 用 `keyshot_status` 检查 HTTP、stopping、jobs、dispatchMode 和 timerTicks；在空闲时隔一小段时间观察 timerTicks 是否继续增长。任务进行中定时计数暂停可能属于正常情况。有已返回的 job ID 时先查询 `keyshot_get_job`。连接恢复后先读场景，确认导入或修改是否已经发生，再决定是否重试。若端口可连接但 HTTP 也超时，检查 KeyShot 的日志和报错、原生操作状态与桥接控制台。必要时使用已支持的 stop 命令正常停止，再在 KeyShot 中运行桥接脚本。KeyShot 重启后需重新启动桥接，旧任务 ID 可能失效，重新获取场景节点。保留未保存场景和已有输出。
- 在一次台灯实测中，导入结果为 9 个对象、27 个 NURBS 面和 0 个三角形，切换 GPU 后出现模型报错及桥接超时。日志发现 wglMakeCurrent() failed。日志证明存在图形上下文异常，但无法单独确定超时的具体内部原因。当前 MCP 场景接口不能直接证明 GPU 模式已启用，需结合 KeyShot 界面或可用渲染模式信息确认，不能凭导入成功声称 GPU 渲染成功。

## 渲染前检查模型方向

- 每次提交正式渲染前，检查当前模型的实际朝向、上下方向、正反面及与地面的关系。结合用户指定的姿态、源模型坐标轴、参考图或 KeyShot 视口判断，尤其注意跨软件导入造成的旋转、侧躺和倒置。保留用户有意设置的倾斜或摆放姿态。
- 发现方向错误时，先纠正相关模型或模型组的旋转及必要的落地位置，再重新检查方向、构图与相机。相机绕转或 HDRI 旋转不能纠正模型自身的坐标方向。保持模型的比例和各零件之间的相对位置。
- 当前 `keyshot_get_scene` 不返回模型变换矩阵，`keyshot_set_camera` 仅调整相机。结合可用的视口、源建模软件或其他受支持的模型变换操作完成检查与纠正。如果缺少判断依据或调整能力，说明具体问题并取得必要的信息或操作支持，再继续正式渲染。
- 在确认模型方向正确且相关调整生效后，才调用 `keyshot_render_image`。重新导入或改变模型姿态后，重新执行方向检查。
