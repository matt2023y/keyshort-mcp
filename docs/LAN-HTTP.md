# Windows KeyShot 局域网配对

仅用于可信局域网。HTTP 明文传输令牌和指令。不要将端口映射到公网。公网发行包不含配对信息，私有 ZIP 和解压目录含桥接令牌，切勿发布或提交。控制端运行 Go，Windows 无需另外安装 Python。

## 已配对的 Windows 直接升级

1. 先用控制端 `make stop` 或旧包的 `STOP.cmd` 停止仍在运行的旧脚本。等正在进行的导入或渲染结束。已经停止的可直接进入下一步。
2. 源码目录运行 `make bridge-script`，或在发行包根目录运行 `python3 scripts/lan-http.py background`。将生成的 `dist/keyshot_bridge.py` 单独复制到 Windows。它在 Windows 优先读取 `%USERPROFILE%\.config\keyshot-mcp\lan.json`，不修改配对信息和防火墙，无需重新安装。
3. 在 KeyShot 的 **Window → Scripting Console → Scripts** 加载并运行这个新文件，避免再点之前导入的 30 秒或 5 分钟版。看到 `Background mode` 后点右上角 ×。在控制端运行 `make doctor`，检查 `dispatchMode` 为 `windows-timer` 且 `sceneRead` 为 `true`。

## 1. 在控制端生成私有包

按 README 完成初始化。以下命令在项目或解压目录运行。配对工具需要控制端 Python 3.9+ 标准库。将示例地址换成 Windows 局域网 IPv4。

```sh
python3 scripts/lan-http.py pack --host 192.168.1.20
```

源码也可用 `make lan-pack KS_HOST=192.168.1.20`。默认通过路由推断控制端 IPv4，多网卡时加 `--client` 或 `KS_CLIENT`。支持 `--port`、`--idle`、`--output`，对应 KS_PORT、KS_IDLE、KS_OUTPUT。默认端口 47831，空闲秒数 0 表示持续运行。输出到 .local/KeyShot-LAN.zip，已有包不会覆盖。更换设备时可指定其他输出文件。

## 2. 在 Windows 安装和启动

复制私有 ZIP，解压全部文件，普通用户打开 PowerShell，在解压目录执行 `.\keyshot.ps1` 并选择 1 安装。它使用当前用户目录下的 .config/keyshot-mcp/lan.json 和 KeyShot-MCP 工作目录。旧配置匹配时保留原有目录与 idleSeconds。安装后只需运行 `keyshot_bridge.py`，旧启动器可以从 KeyShot 脚本列表移除。若本机与局域网配置同时存在，默认选择局域网配置；需要切换到本机模式时，先正常停止旧桥接，再显式指定 KEYSHOT_MCP_CONFIG 指向 config.json 并运行脚本。更换主机、客户端或令牌时先停止旧桥接，备份并重命名旧 lan.json 后重新安装。原先本机 config.json 不变。

在 KeyShot 的 **Window → Scripting Console → Scripts** 中运行安装提示中的 `keyshot_bridge.py`。看到 `Background mode` 后可关闭控制台。桥接随 KeyShot 进程退出，重新打开 KeyShot 后需再运行一次。重复运行会提示已有后台会话。若 Windows 限制 PowerShell 脚本，请按组织签名策略处理，勿全局关闭安全策略。

在 `lan.json` 中省略 `idleSeconds` 或设为 0 时持续运行。正整数表示空闲退出秒数，重启桥接后生效，健康检查不会重置计时。单独停止可用 `make stop` 或 Windows 的 `.\keyshot.ps1 stop`。后者通过 `lan.stop` 文件请求退出。已开始的原生任务仍需等待完成。

### Windows 管理入口

在解压目录打开 PowerShell，执行：

```powershell
.\keyshot.ps1
```

菜单提供安装/更新、诊断、防火墙放行、冲突修复、停止桥接和撤销防火墙规则。安装时在同一个 PowerShell 窗口执行以下命令（执行策略设置仅对当前进程生效）。

第一步，设置当前进程的执行策略。

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
```

第二步，在同一个 PowerShell 窗口安装。

```powershell
.\keyshot.ps1 install
```

其余操作也可传入对应的英文模式，适合自动化调用。防火墙修改需在管理员 PowerShell 中执行。

## 3. 从控制端验证

```sh
python3 scripts/lan-http.py check --host 192.168.1.20
python3 scripts/lan-http.py connect --host 192.168.1.20
```

源码可用 `make lan-check KS_HOST=192.168.1.20` 和 `make lan-connect KS_HOST=192.168.1.20`。connect 通过认证后才更新控制端 config.json 的 bridgeUrl。已配置环境变量 KEYSHOT_BRIDGE_URL 或 KEYSHOT_BRIDGE_TOKEN 时，运行中的 MCP 会优先使用它们，请核对覆盖值。重启 MCP 客户端后调用 keyshot_status 和 keyshot_get_scene，或运行 Go 可执行文件的 doctor 子命令。导入和输出使用 Windows 工作目录里的绝对路径，桥接不传输文件。

## 4. 故障处理

KeyShot 进程退出或 GPU 故障时，可在原私有包解压目录（使用包含新版管理入口的私有包）打开 PowerShell，运行 `.\keyshot.ps1 crash`。Windows 会生成 `%USERPROFILE%\.config\keyshot-mcp\last-crash-report.json`，包含上次任务记录、心跳、进程状态、原生日志尾部、Windows 应用崩溃和驱动事件、Crashpad 转储信息。默认收集过去 60 分钟的事件，可使用 `-LookbackMinutes 120`。此操作依赖本机诊断数据，在桥接断开时也可执行，不需要额外网络端口。

- 新版 `/health` 提供 `dispatchState`（ready、busy、stalled、stopping）、`dispatchAgeSeconds`、`activeJob` 和 `stopReason`。无活动任务且界面心跳超过 5 秒没有更新时显示 stalled。KeyShot 界面仍可操作时重新运行新版脚本可重新注册失效定时器，保留队列。
- Windows 本机 `%USERPROFILE%\.config\keyshot-mcp\lan.status.json` 每约 2 秒记录 PID、更新时间、任务及心跳状态，并在 HTTP 服务退出时记录停止原因。文件不含密钥。KeyShot 进程挂起或崩溃时，文件也可能停止更新。恢复 KeyShot 后重新检查场景与任务，避免重复导入或渲染。

- 无监听或连接被拒绝时检查脚本选择、端口冲突和空闲退出。
- 如果 HTTP 可连但场景读取超时，在 KeyShot 空闲时隔几秒运行两次 `make status`。后台模式的 `timerTicks` 应持续增加。若无变化或启动时提示缺少 ctypes、GUI 线程或定时器，请记录提示和 KeyShot 版本。必要时停止桥接，在 `lan.json` 中加入 `"windowsBackground": false` 并重新运行脚本，恢复需要保留控制台的前台模式。移除该设置即可重新启用后台模式。
- HTTP 401 表示需要核对配对令牌。连接重置时核对 allowedClient、VPN 和实际出口 IP。
- 超时先在 Windows 执行 `.\keyshot.ps1 diagnose`，检查监听进程、当前网络类型和入站阻止规则。若访问被拒绝，可在管理员终端运行诊断。
- 需要放行时，确认网络可信后以管理员身份执行 `.\keyshot.ps1 allow`。范围限定为当前网络类型、实际 KeyShot 程序、客户端和服务端地址以及单个 TCP 端口。旧规则已允许访问时无需重复操作。
- 明确阻止规则优先。仅在诊断确认有一条匹配的本地全端口阻止规则、默认入站阻止且获准修改时，以管理员身份执行 `.\keyshot.ps1 repair`。它调整该程序的 TCP 阻止范围，保留 UDP。已有其他允许规则也可能在该端口生效，请事先核查。策略受管或规则不明确时停止并联系管理员。失败后核对实际状态，勿重复执行。管理员执行 `.\keyshot.ps1 undo` 可按备份恢复并移除本版本的放行规则，换地址前应先撤销旧设置。
