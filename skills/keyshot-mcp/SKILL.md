---
name: keyshot-mcp
description: 安装、配对和诊断 KeyShot Studio 2025 的 MCP 桥接，使用 Go MCP Server 读取和编辑场景、材质、相机及渲染任务，适用于本机或可信局域网中的 Windows KeyShot。
---

# KeyShot MCP

## 配置 KeyShot 桥接

本技能面向已经安装 Skill 和 Go MCP Server 的用户。用户说“配置 KeyShot”“安装 KeyShot”“重装 KeyShot 插件”时，默认配置或更新 KeyShot 内的 Python 桥接，沿用当前注册的 MCP Server、可执行文件及用户配置。无需选择 Go 发行包、解压 Go 包、执行 setup、重新编译、初始化或注册 MCP Server。仅在用户明确要求安装/更新 MCP Server 本身时，另行处理服务端安装。

先从已有配置和用户描述判断 KeyShot 与 MCP Server 是否同机，确认 KeyShot 版本、目标系统。异机连接时核对 Windows 地址、控制端实际来源 IPv4、端口及现有配对信息。优先复用已确认的参数。使用本技能随附的项目或插件根目录（本文件上两级）。在该目录寻找桥接和配对工具。不要回显令牌。

**首次配置、重装、升级和重新配对都应提供完整的编号步骤。** 根据所选连接方式，写清每一步在什么电脑上执行、下载或复制哪个文件、解压位置、终端命令、KeyShot 控制台的实际脚本位置及最后的验证。已经处理过的步骤可注明完成，仍应将本次所需的完整桥接操作顺序交付用户。实际路径和 IP 使用当前任务的已知值。可以直接执行的操作自行完成，需用户在目标 KeyShot 电脑上完成的操作单独明确。

用户明确要求 dry run 时，按以下流程模拟操作、给出完整步骤和预期输出，标明未执行的操作。收到实际打包或配置指令后，执行对应步骤。

### 本机配置或重装（Windows / macOS）

1. **先提供桥接脚本**。每次本机配置或重装，先自行准备可以直接在 KeyShot 中运行的单文件 `keyshot_bridge.py`，确认文件存在，再在回复开头提供可点击的下载链接和实际绝对路径。如果已安装插件带有 `bridge/keyshot_bridge.py`，可直接提供该文件或复制到用户方便打开的位置。如果当前 Skill 指向源码项目，自行执行 `python3 scripts/lan-http.py background`（Windows 可使用 `python` 或 `py -3`）或 `make bridge-script`，生成 `dist/keyshot_bridge.py` 后交付。使用这个实际文件给出后续加载步骤，用户无需自行查找、生成或打包脚本。dry run 中只链接实际存在的脚本，并标明模拟操作。
2. **核对现有配置**。读取当前 MCP Server 使用的配置路径（默认 `~/.config/keyshot-mcp/config.json`），确认客户端 bridgeUrl 为 `http://127.0.0.1:47831` 或实际本机端口，桥接 bridgeHost 为 127.0.0.1 或未配置，bridgePort 与地址一致。如果原来使用局域网连接，备份并将客户端地址改回本机回环地址，保留密钥、允许目录和其他设置。Windows 存在旧 lan.json 时，统一脚本优先读取它；切换本机模式前需正常停止旧桥接，备份并重命名旧 lan.json，或让 KeyShot 进程通过 KEYSHOT_MCP_CONFIG 明确选择本机 config.json。核对 MCP 环境变量覆盖。首次运行桥接可生成缺失的本机配置。
3. **在 KeyShot 中运行脚本**。保存当前场景，重装时等旧任务完成并通过已安装 Go 客户端的 stop 命令正常停止旧桥接。打开 KeyShot Studio 的 **Window → Scripting Console → Scripts**，加载步骤 1 的实际 Python 文件，选中后点击 Run。重装时重新加载新版文件。确认输出中的配置路径、监听地址和 ready 提示。Windows 显示 Background mode 后可关闭控制台，保持 KeyShot 主程序打开；macOS 或显式前台模式下保留控制台。
4. **验证连接**。通过现有 MCP 调用 `keyshot_status` 和 `keyshot_get_scene`（limit=1）。必要时使用当前已安装的 Go 二进制执行 doctor 子命令，报告实际场景读取情况。Windows 后台模式确认 dispatchMode=windows-timer、空闲时 timerTicks 持续增长。若客户端连接参数通过环境变量覆盖且发生变化，重新加载现有 MCP 连接即可。同机回环连接无需局域网私有包或防火墙放行。

### 异机配置或重装（Windows KeyShot）

1. **生成 Windows 桥接安装包**。控制端使用当前已安装 MCP Server 的配置与令牌，在项目或插件根目录运行下列命令，将示例地址换成实际地址和输出文件路径。控制端的配对工具使用 Python 3.9+ 标准库；Windows 控制端可使用 `python` 或 `py -3`。

   ```sh
   python3 scripts/lan-http.py pack --host 192.168.1.20 --client 192.168.1.21 --port 47831 --idle 0 --output KeyShot-LAN.zip
   ```

   默认端口 47831，idle 0 表示不自动退出。重装相同配对时复用原令牌与既有配对参数。若已有同名 ZIP，使用新文件名。生成的私有 ZIP 仅包含 keyshot.ps1、keyshot_bridge.py、pair.json。将 ZIP 下载链接或实际文件位置交付用户。私有包包含令牌，仅交付可信的目标用户和电脑。
2. **在 Windows 解压**。将私有 ZIP 复制到 KeyShot 所在的 Windows 电脑，完整解压到明确位置（例如 `C:\KeyShot-MCP-Setup`）。在旧安装升级时，保存当前场景，等待任务空闲，通过旧私有包的 PowerShell 管理入口或已安装 Go 客户端请求正常停止旧桥接。
3. **在 Windows 安装或重装桥接**。在解压目录打开 PowerShell。若需切换目录，使用实际路径执行 Set-Location。以下两条命令必须按顺序分别使用两个独立的 PowerShell 代码块展示，方便用户逐条复制执行。

   第一步，设置当前进程的执行策略。

   ```powershell
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
   ```

   第二步，保持同一个 PowerShell 窗口，执行安装。

   ```powershell
   .\keyshot.ps1 install
   ```

   首次安装、重装及重新配对的交付步骤均包含上述两条完整命令，进入实际解压目录后在同一个 PowerShell 窗口执行。Process 作用域仅在当前 PowerShell 进程内生效，关闭窗口后恢复。仅运行可信的本项目脚本。若组织组策略限制执行，则按实际报错处理。也可以运行 `.\keyshot.ps1` 后选择菜单 1。脚本创建或复用 `%USERPROFILE%\.config\keyshot-mcp\lan.json`，将桥接安装到 `%USERPROFILE%\.config\keyshot-mcp\keyshot_bridge.py`。已有配对匹配时保留配置及允许目录和空闲设置，脚本变化时备份旧文件。配对冲突按下面的重新配对流程处理。
4. **在 Windows KeyShot 中运行脚本**。打开 KeyShot Studio 2025 的 **Window → Scripting Console → Scripts**，加载安装提示中给出的实际绝对路径（例如 `C:\Users\用户名\.config\keyshot-mcp\keyshot_bridge.py`），选中后点击 Run。向用户提供已知的完整路径，未知账户名时以安装输出为准。重装也要重新加载文件并执行这一步。确认控制台输出 ready、正确监听地址和 lan.json 路径。看到 Background mode 后可关闭脚本控制台，并保持 KeyShot 主程序打开。退出 KeyShot 后再次使用时需重新运行脚本。
5. **更新现有 MCP 的目标地址并验证**。若配置中已是目标地址，直接使用现有 MCP 验证。目标变化时在控制端使用实际 IP 和端口执行：

   ```sh
   python3 scripts/lan-http.py connect --host 192.168.1.20 --port 47831
   ```

   认证成功后保存 bridgeUrl；如有环境变量覆盖或运行中连接缓存，刷新现有 MCP 连接使参数生效。通过已安装 MCP 调用 `keyshot_status` 和 `keyshot_get_scene`（limit=1），必要时执行已安装 Go 客户端的 doctor。确认目标主机、场景读取、后台状态和持续心跳。连接验证成功即完成配置。只有实际网络连接失败时才进入下文的网络排障流程。导入与输出路径均为 Windows 上已有的绝对路径。

### 重装与重新配对

- 普通重装：同机执行上述本机 1–4 步，异机执行上述异机 1–5 步。原 Go MCP Server 已安装，继续沿用。已配对的 Windows 也可以直接复制新版单文件桥接进行升级，但交付用户的操作步骤仍需写清下载/保存位置、停止旧任务、KeyShot 控制台重新加载并运行、最终连接验证。
- 地址、端口或令牌变化时：先保存场景，等原生任务完成，使用旧私有包内 `.\keyshot.ps1 stop` 正常停止桥接。确认停止后按需使用旧包 `.\keyshot.ps1 undo` 恢复旧规则。备份并重命名旧 lan.json，使用新的私有 ZIP，依次解压、执行 `.\keyshot.ps1 install`、在 KeyShot 控制台加载并运行安装后的脚本，最后更新现有 MCP 的连接地址并验证。保留或合并原有允许目录等用户配置。
- 显示 already running 时检查旧会话状态；需要重新加载同版本脚本时先正常停止，再运行已安装的新版脚本。忙碌时等待原生任务结束。

## 排障

安装、重装和升级的正常步骤以启动桥接、直接验证 MCP 连接为准。防火墙检查仅在网络连接实际失败时引导执行，正常安装流程及成功的 dry run 中不列防火墙检查或放行作为操作步骤。

### 网络不通时

1. 从控制端检查目标地址、端口、来源网卡和连接重试结果。核对 KeyShot 是否已运行桥接及本机监听、心跳状态。HTTP 401 优先核对配对，不修改防火墙。
2. 如果 Windows 桥接已启动但 TCP 连接失败或持续超时，引导用户在私有包解压目录打开 PowerShell，执行 `.\keyshot.ps1 diagnose`，核对网络类型、监听进程和防火墙规则。
3. 诊断确认需要放行时，使用管理员 PowerShell 执行 `.\keyshot.ps1 allow`。明确存在受支持的本地 TCP 阻止规则且获准修改时，执行 `.\keyshot.ps1 repair`。修改后读回实际规则，再验证连接。撤销使用 `.\keyshot.ps1 undo`。
4. 连接恢复后重新调用 keyshot_status 和 keyshot_get_scene，确认场景读取及心跳。窗口无响应时先尝试 keyshot.ps1 stop 或客户端 stop，避免丢失未保存场景。

- 新版客户端自动重试临时连接失败和任务查询超时，单次请求最多尝试 4 次。提交请求在建立连接前失败时可重试；若响应丢失或已返回任务 ID，优先查询已有任务，避免重复导入、修改或渲染。连续超时后根据本机心跳和 TCP 连接情况定位故障。

- 新版桥接状态包含 `dispatchState`、`dispatchAgeSeconds`、`activeJob` 和 `stopReason`。HTTP 正常且 dispatchState=stalled 表示没有正在运行的任务，但界面调度已至少 5 秒未推进。dispatchState=busy 表示存在原生操作，长时间渲染时可能出现。空闲且定时消息停滞时，在可响应的 KeyShot 界面重新运行新版脚本，可重新注册定时器并保留任务队列。
- HTTP 失联时检查 KeyShot 主机的 `%USERPROFILE%\.config\keyshot-mcp\lan.status.json`（同机配置使用 config.status.json），比较 updatedAt、timerTicks 和 activeJob。心跳文件也停止更新时，检查进程是否存活以及原生渲染或图形上下文是否卡住。若整个进程无法执行 Python，需先恢复 KeyShot；保留场景并在恢复后验证连接和任务状态。

### 原生错误诊断

- 普通 MCP 操作出错时读取返回的 `job`（包含 `errorType`、`errorTrace`、`diagnostics` 等字段）；异步渲染通过 `keyshot_get_job` 读取相同信息。`nativeLogLines` 是任务执行期间新增的 KeyShot 错误或警告日志，`possibleDialogs` 是 Windows 可读取的疑似对话框信息，两者属于诊断证据。
- 若任务仍在运行或调度停滞，先查询 `keyshot_status` 和已有任务，结合本机状态文件与 KeyShot 原生日志判断错误。检查 `nativeFindings` 与 `renderEngine`，发生进程退出时使用保留的 `.job.json`/`.interrupted.json`，Windows 运行新版 `.\keyshot.ps1 crash` 并读取 `%USERPROFILE%\.config\keyshot-mcp\last-crash-report.json`，汇总任务、应用崩溃/显卡驱动事件与转储元数据。日志路径见 [KeyShot 官方说明](https://support.keyshot.com/en/knowledge-base/keyshot-file-paths)。自绘弹窗及整个进程的崩溃可能无法返回具体内容。
- 原生错误或读回不符时重新读取场景，确认是否已有部分修改，再决定修复方式。不要自动关闭错误或确认弹窗，也不要盲目重试原生操作。

## 场景操作

先记录当前场景、未保存状态和节点 ID。文件使用 KeyShot 主机 allowedRoots 内的绝对路径。跨机文件需先确认目标端可见，工具不会自动传输。需要替换未保存场景或覆盖输出时先确认授权。编辑后读回结果。渲染返回任务 ID 后用 keyshot_get_job 观察终态，确认输出路径和字节数。请求超时先查任务和现场，避免重复导入或渲染。长任务在原生调用返回前可能无法停止。

## GPU 渲染与 Rhino 模型交付

- 先确认目标渲染模式。KeyShot Studio 2025 的 GPU 渲染使用三角网格，纯 NURBS 对象可能不可见或触发 Geometry NURBS is not supported 错误。CPU 模式可继续使用精确曲面。参见 [KeyShot 官方 NURBS 排障说明](https://support.keyshot.com/en/knowledge-base/resolving-geometry-nurbs-is-not-supported-for-object-in-keyshot)。
- 从 Rhino 交付 GPU 渲染模型时，保留原始 CAD 文件，在独立渲染副本中按零件生成高精度三角网格。保留单位、比例、装配位置、零件编号、物体颜色和渲染材质，检查曲线轮廓、法线、网格有效性及实体闭合性。可使用经验证的网格 3DM 或其他 KeyShot 支持的网格格式。使用 CAD 文件导入时可关闭 Import NURBS 选项。已导入的曲面可使用 KeyShot 的 Re-Tessellate 转换为网格。
- 导入后、切换 GPU 模式前以及正式 GPU 渲染前，读取 `keyshot_get_scene` 的 info.triangles、info.nurbs、info.objects 和树节点，核对预期零件与网格。有 NURBS 且 triangles=0 时，先完成网格转换再切换 GPU。对于混合几何场景，整体三角形计数大于零仍需检查每个参与渲染的零件，确保其几何与 GPU 模式兼容。导入后检查实际姿态、落地和材质。确认几何兼容后，用小尺寸 GPU 预览确认无缺件、破面或明显多边形棱角，再提交正式输出。
- 切换 CPU/GPU 模式后，如果发生模型报错、窗口卡顿或 MCP 超时，先检查 KeyShot 显示的具体错误和场景几何类型。脚本桥接在 KeyShot 进程内部，Windows 后台模式依赖 GUI 线程的定时消息处理，原生渲染或图形上下文异常可能使任务停滞甚至 HTTP 响应超时。不能仅凭超时认定脚本已退出。
- 用 `keyshot_status` 检查 HTTP、stopping、jobs、dispatchMode 和 timerTicks；在空闲时隔一小段时间观察 timerTicks 是否继续增长。任务进行中定时计数暂停可能属于正常情况。有已返回的 job ID 时先查询 `keyshot_get_job`。连接恢复后先读场景，确认导入或修改是否已经发生，再决定是否重试。若端口可连接但 HTTP 也超时，检查 KeyShot 的日志和报错、原生操作状态与桥接控制台。必要时使用已支持的 stop 命令正常停止，再在 KeyShot 中运行桥接脚本。KeyShot 重启后需重新启动桥接，旧任务 ID 可能失效，重新获取场景节点。保留未保存场景和已有输出。
- 在一次台灯实测中，导入结果为 9 个对象、27 个 NURBS 面和 0 个三角形，切换 GPU 后出现模型报错及桥接超时。日志发现 wglMakeCurrent() failed。日志证明存在图形上下文异常，但无法单独确定超时的具体内部原因。新版 `keyshot_get_scene` 在 `lux.getRenderEngine()` 可用时返回 `renderEngine.mode`，渲染任务的 context 也保留实际引擎。旧版 API 返回 unknown 时结合 KeyShot 界面确认。

## 渲染前检查模型方向

- 每次提交正式渲染前，检查当前模型的实际朝向、上下方向、正反面及与地面的关系。结合用户指定的姿态、源模型坐标轴、参考图或 KeyShot 视口判断，尤其注意跨软件导入造成的旋转、侧躺和倒置。保留用户有意设置的倾斜或摆放姿态。
- 发现方向错误时，先纠正相关模型或模型组的旋转及必要的落地位置，再重新检查方向、构图与相机。相机绕转或 HDRI 旋转不能纠正模型自身的坐标方向。保持模型的比例和各零件之间的相对位置。
- 当前 `keyshot_get_scene` 不返回模型变换矩阵，`keyshot_set_camera` 仅调整相机。结合可用的视口、源建模软件或其他受支持的模型变换操作完成检查与纠正。如果缺少判断依据或调整能力，说明具体问题并取得必要的信息或操作支持，再继续正式渲染。
- 在确认模型方向正确且相关调整生效后，才调用 `keyshot_render_image`。重新导入或改变模型姿态后，重新执行方向检查。
