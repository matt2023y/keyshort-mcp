# KeyShot MCP 0.2.0 — Windows 局域网安装包

发布日期为 2026-12-18。本次发布面向 KeyShot Studio 2025，适用于 Windows 上的 KeyShot 与另一台电脑上的 Go MCP Server 配合使用。本说明保存在项目文档中，便于安装、升级和排障。

## 1. 本次更新

- 统一 Python 入口。KeyShot 内只需运行 `keyshot_bridge.py`。Windows 已配对时优先读取 `lan.json`，否则使用本机 `config.json`。可通过环境变量 `KEYSHOT_MCP_CONFIG` 显式指定配置路径。
- 统一 Windows 管理入口。`keyshot.ps1` 提供安装、更新、诊断、防火墙放行与修复、停止、撤销操作，支持交互菜单和命令行模式。
- 后台运行。Windows GUI 线程使用定时消息串行执行 KeyShot API 任务，脚本启动完成后允许关闭 Scripting Console。
- 会话恢复。界面可响应且调度停滞时，重新运行脚本可以重注册定时器并保留队列。升级脚本时，旧会话空闲且监听端口释放后会启动新会话。
- 心跳诊断。健康接口增加调度状态、心跳间隔、活动任务、停止原因，并在 Windows 用户配置目录持续记录本地状态文件。
- 配套 Go MCP Server 提供 15 个工具和有限次数的网络重试。一次连接失败最多尝试 4 次，退避为 250、500、1000 毫秒。已提交的任务继续使用原任务 ID 查询。
- 配套 KeyShot Skill 增加 GPU 几何兼容性检查、Rhino 网格交付和渲染前模型方向复核。

## 2. 压缩包文件

| 文件 | 功能 |
| --- | --- |
| `keyshot.ps1` | Windows PowerShell 管理入口，负责安装、升级、诊断、停止及防火墙操作 |
| `keyshot_bridge.py` | 在 KeyShot 内运行的通用桥接脚本，包含 HTTP 服务、任务队列、后台调度和原生 API 调用 |
| `pair.json` | 此安装包专属的局域网配对信息，包括目标地址、允许的控制端、端口、空闲退出时间及桥接令牌 |

局域网安装包仅包含上述三个文件。

Windows 端使用 KeyShot 自带的 Python 和 lux 模块，无需额外安装 Python 或 pip 依赖。Go MCP Server 运行在控制端，使用独立二进制发行包。

## 3. 安装前准备

- Windows 电脑安装具备 Scripting 功能的 KeyShot Studio 2025。
- 控制端与 Windows 电脑位于可信局域网，双方 IPv4 地址与本包配对信息匹配。
- 控制端已初始化 Go MCP Server，拥有与本包配对的桥接令牌。
- 普通账户即可安装和更新桥接文件。防火墙放行、修复及撤销需使用管理员 PowerShell。

配对令牌保存在私有 ZIP 与解压目录内。请仅在可信设备之间传输这些文件。桥接使用带 Bearer 认证的 HTTP，并限制来源 IPv4；局域网通信为明文，不应将端口映射至公网。

## 4. 首次安装

### 步骤一 — 安装文件和配对信息

将 ZIP 复制到目标 Windows 电脑并完整解压。在解压目录打开 PowerShell，执行：

```powershell
.\keyshot.ps1
```

选择菜单 1，或者直接执行：

第一步，设置当前进程的执行策略。

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
```

第二步，在同一个 PowerShell 窗口安装。

```powershell
.\keyshot.ps1 install
```

执行策略设置仅在当前 PowerShell 进程内生效。

安装程序在当前用户目录下创建或复用以下文件：

| 路径（相对于用户目录） | 用途 |
| --- | --- |
| `.config\keyshot-mcp\lan.json` | Windows 桥接配对配置 |
| `.config\keyshot-mcp\keyshot_bridge.py` | 安装后的通用脚本 |
| `KeyShot-MCP\` | 默认允许访问的模型及渲染输出目录 |

已有配对信息一致时保留配置内容，包括允许目录和空闲退出设置。桥接源码变更时安装程序保留旧文件备份。配对地址或令牌不一致时会提示冲突，原配置需要先备份并确认后再重新配对。

安装成功时会显示实际脚本路径。若 Windows 限制 PowerShell 脚本执行，请按系统或组织的签名策略处理。

### 步骤二 — 在 KeyShot 中启动桥接

1. 打开 KeyShot Studio 2025。
2. 进入 **Window → Scripting Console → Scripts**。
3. 加载安装后的 `keyshot_bridge.py` 并运行。
4. 确认输出包含以下提示，端口和配置路径应与本机匹配。

```text
KeyShot MCP bridge ready on <Windows IPv4>:47831
Configuration: <user profile>\.config\keyshot-mcp\lan.json
Idle timeout (seconds, 0 = off): 0 ...
Background mode. You can close the Scripting Console. Keep KeyShot open.
```

看到 Background mode 后可以关闭脚本控制台。保持 KeyShot 主程序运行。退出 KeyShot 后，下次启动需再次运行脚本。

### 步骤三 — 从控制端检查

在控制端的项目源码目录运行：

```sh
make status
make doctor
```

如果使用 Go 编译包，可在终端直接执行包内的 `keyshot-mcp-go`（Windows 为 `keyshot-mcp-go.exe`），参数分别为 `status` 和 `doctor`。

正常后台会话的状态包含：

- `dispatchMode` 为 `windows-timer`。
- 空闲时 `dispatchState` 为 `ready`，`timerTicks` 持续增长。
- `stopping` 为 `false`。
- `doctor` 返回 `sceneRead: true`，说明实际场景读取成功。

已存在合法的防火墙放行规则时可直接连接。若 TCP 不通，按第 7 节诊断。

## 5. Windows 管理菜单及命令行

在解压目录运行 `.\keyshot.ps1` 即可显示菜单。所有操作均可使用直接命令。

| 菜单 | 命令 | 用途 |
| --- | --- | --- |
| 1 | `.\keyshot.ps1 install` | 安装或更新桥接 |
| 2 | `.\keyshot.ps1 diagnose` | 检查监听、进程、当前网络类型和防火墙规则 |
| 3 | `.\keyshot.ps1 allow` | 管理员创建限定 KeyShot 程序、端口和两端 IP 的放行规则 |
| 4 | `.\keyshot.ps1 repair` | 管理员修复已确认的本地 TCP 全端口阻止规则 |
| 5 | `.\keyshot.ps1 stop` | 请求停止后台桥接 |
| 6 | `.\keyshot.ps1 undo` | 管理员撤销本版本防火墙修改 |
| 0 | 菜单退出 | 退出 PowerShell 管理菜单 |

安装、诊断和停止可按需执行。防火墙修改属于独立操作，应在确认网络可信和具体规则后选择。修复操作需要已验证的放行规则及单一匹配的本地 TCP 阻止规则，脚本先备份原规则，再进行端口例外修改。撤销操作会恢复备份记录并移除本版本添加的放行规则。

## 6. 已安装用户升级

1. 保存当前场景，等正在运行及排队的任务处理完成。
2. 使用新压缩包执行 `.\keyshot.ps1 install` 更新脚本并保留配对配置。
3. 在 KeyShot 中重新加载并运行安装后的 `keyshot_bridge.py`。旧的 `keyshot_lan.py` 启动器可从脚本列表移除。
4. 若旧会话版本不同且处于空闲状态，新版会正常接管。若仍提示旧会话忙碌，请等待任务完成或先用管理菜单停止桥接，再启动新版。
5. 关闭控制台后，运行 `doctor` 验证连接及场景读取。

只更新 Python 桥接时，也可直接加载新包内的 `keyshot_bridge.py`，复用已安装的 `lan.json`。日后运行时应选择同一份最新版脚本。重新建立桥接会话会清除内存中的旧任务历史。

如需停止，使用菜单 5 或 `make stop`。管理脚本会生成 `lan.stop`，请求桥接在当前原生工作返回后退出。已开始的渲染仍需等 KeyShot 完成或通过应用自身功能处理。

## 7. 故障诊断

### 无法连接

先选择菜单 2。检查 Windows 地址、控制端来源 IP、TCP 47831（或配对指定端口）、KeyShot 监听进程及防火墙。确认当前网络类型后，再按需选择菜单 3 放行。

如果放行后仍被本地 KeyShot TCP 全端口规则阻止，按诊断结果评估是否使用菜单 4。对于系统策略受管或规则不明确的情况，请交由管理员核对。更换配对地址前，先用菜单 6 恢复此前的防火墙修改。

### HTTP 401

核对控制端和 Windows `lan.json` 的配对令牌是否一致，确认客户端是否通过环境变量覆盖连接地址或令牌。不要在日志或截图中输出令牌。

### 脚本失联或场景查询超时

Windows 普通 PowerShell 可使用以下命令读取本机诊断信息：

```powershell
Get-Content "$env:USERPROFILE\.config\keyshot-mcp\lan.status.json"
Get-NetTCPConnection -LocalPort 47831 -State Listen
```

如果使用其他端口，将第二行替换成实际端口。

| 状态 | 含义及处理 |
| --- | --- |
| ready | 界面调度正常，若仍出现连接超时，检查局域网、VPN 和防火墙 |
| busy | 正在执行原生任务，查看 activeJob 和开始时间 |
| stalled | 没有活动任务且界面调度已至少 5 秒未推进，界面可响应时尝试重新运行脚本 |
| stopping | 正在退出，等待原生任务及监听结束 |

`lan.status.json` 每约 2 秒记录 PID、更新时间、心跳和任务状态。如果文件停止更新，同时 KeyShot 无法响应，应首先检查 KeyShot 程序和图形上下文。此文件不含密钥。

Go 客户端自动重试临时网络连接失败和安全查询。若提交响应丢失，先确认已有任务或场景，避免重复导入、保存或渲染。

### GPU 渲染异常

从 Rhino 交付至 KeyShot GPU 模式的模型应提前生成高精度三角网格，保留原 CAD、组件编号、单位和材质。切换 GPU 前核对场景的 NURBS 和三角形数量，检查每个渲染零件兼容性。导入后复核模型朝向、落地及相机，再进行小尺寸预览。具体说明见 [KeyShot 官方 NURBS 故障说明](https://support.keyshot.com/en/knowledge-base/resolving-geometry-nurbs-is-not-supported-for-object-in-keyshot)。

整机或 KeyShot 进程因图形异常挂起时，内置 Python 也可能停止工作。需要先恢复 KeyShot 程序，再确认后台桥接及任务。

## 8. 使用范围与限制

- Go MCP Server 支持场景读取、模型导入、场景保存、相机、材质、可见性、环境、图像渲染以及任务查询和取消，共 15 个工具。
- 输入输出路径均为 KeyShot 主机的绝对路径，且应在 `allowedRoots` 内。跨机器文件需另行复制到 Windows，桥接没有文件传输接口。
- 原生任务按队列顺序执行。渲染提交返回任务 ID，通过 `keyshot_get_job` 确认 succeeded 及输出路径后才算完成。
- 运行中的原生操作可能影响界面响应、后台心跳和 HTTP 连接；脚本无法强制中断这些操作。
- Windows 后台模式依赖 KeyShot 界面线程和内置 ctypes。必要时可在配置中设置 `"windowsBackground": false` 后重新运行，恢复需要保留脚本控制台的前台模式。
- 当前 MCP 接口未提供直接旋转模型或切换 CPU/GPU 渲染引擎的工具。模型方向和渲染引擎需要结合 KeyShot 界面或源建模软件确认。

## 9. 验证范围

- 已通过 Go 竞态检查、Python 标准库桥接测试、stdio 和 HTTP MCP 集成测试、五个平台 Go ZIP 校验。
- 已有 Windows KeyShot 2025.1 实机记录确认关闭控制台后脚本仍能运行、后台升级接管成功且场景读取正常。网络间歇性 TCP 超时仍可能发生。
- 本次统一 Python 入口通过模拟本机和局域网测试。新版 PowerShell 菜单尚未在 Windows 实机验证。
- 长时间运行、真实 GPU 原生渲染以及图形上下文异常后的恢复能力仍需进一步实机验证。
