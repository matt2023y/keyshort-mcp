# 编译包接入步骤

这是可分发的 MCP server 与 KeyShot 桥接脚本包。先解压到固定目录，再初始化；不要直接从 ZIP 内启动。

1. macOS / Linux 运行 `sh ./scripts/setup.sh`；Windows 运行 `scripts\setup.cmd`。发行包含指定系统和 CPU 的独立 Go 二进制。
2. 初始化会创建或复用 `~/.config/keyshot-mcp/config.json`，写入本机绝对路径到包内 `.mcp.json`。初始 `.mcp.json` 只是相对路径模板，**必须先完成这一步再接入客户端**。移动解压目录后重新初始化。
3. 如 KeyShot 位于另一台 Windows，改用 [局域网配对流程](docs/LAN-HTTP.md)。同机时在 KeyShot Studio 2025 的 **Window → Scripting Console → Scripts** 加载并运行包内 `bridge/keyshot_bridge.py`。KeyShot 需要具备 Scripting 功能。桥接不由 MCP server 自动启动。
4. 将生成的 `.mcp.json` 配置加入 MCP 客户端；用于 Codex plugin 时选择当前包目录，清单在 `.codex-plugin/plugin.json`。
5. Windows 看到 `Background mode` 后可以关闭脚本控制台，保持 KeyShot 打开。调用 `keyshot_status` 和 `keyshot_get_scene` 检查连接和场景读取。默认文件目录为 `~/KeyShot-MCP`，可在用户配置的 `allowedRoots` 中添加已存在的绝对目录。

Go 服务复用用户已有的桥接配置。密钥在目标机器初始化时生成，不随包分发。

Python 插件只使用标准库和 KeyShot 自带的 `lux`，无需安装第三方 Python 包或额外 Python 环境，任务队列由内置 `list` 数组实现。包内 `THIRD_PARTY_LICENSES.txt` 汇总 MCP server 依赖的许可声明。

`build-info.json` 标明包类型、平台与版本；发布目录中的 `SHA256SUMS` 可校验 ZIP 完整性。每个包包含构建依赖清单和第三方许可证。

这些包通过模拟桥接进行协议测试。Windows KeyShot 2025.1 已实测关闭脚本控制台后仍可通过 Go MCP 读取场景。长期运行和原生渲染尚未实测。开发说明见 `README.md`，Go 和打包说明见 `docs/GO_AND_PACKAGING.md`。
