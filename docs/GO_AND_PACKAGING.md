# Go MCP Server 与编译包

`go-server/` 使用官方 `modelcontextprotocol/go-sdk`，提供 15 个 MCP 工具。KeyShot 内部运行 `bridge/keyshot_bridge.py`，使用标准库和内置 lux。

## 从源码运行

需要 Go 1.25+。在项目根目录运行

```sh
make install
make setup
```

二进制在 `dist/go/keyshot-mcp-go`（Windows 为 .exe）。初始化生成 `.mcp.json` 和 `.local/mcp-go.json`，并复用已有的 `~/.config/keyshot-mcp/config.json`。初始化时会迁移客户端配置中的旧 KeyShot 入口，保留其他 MCP 服务。

默认 stdio 进程由 MCP 客户端管理。手动启动可用 `make start`。需要 HTTP 时用 `make http`，默认 `http://127.0.0.1:47832/mcp`，使用用户配置中的 `mcpToken` 认证。

控制端与 KeyShot 位于不同机器时使用[局域网配对流程](LAN-HTTP.md)。Go 客户端沿用 `KEYSHOT_MCP_CONFIG`、`KEYSHOT_BRIDGE_URL`、`KEYSHOT_BRIDGE_TOKEN`、`KEYSHOT_REQUEST_TIMEOUT_MS`、`MCP_HTTP_TOKEN`、`MCP_HOST`、`MCP_PORT`。临时连接故障最多尝试 4 次，已提交任务通过原 ID 查询。

## 编译和打包

```sh
make package       # 本机 Go 包
make package-all   # 五个平台的 Go 包
make verify-packages
```

输出目录为 `dist/packages/`。默认目标为 macOS arm64/amd64、Windows amd64、Linux amd64/arm64。Linux 包用于控制端，KeyShot 桥接运行在具备 KeyShot 的机器上。

可指定其他 Go 目标

```sh
python3 packaging/package.py --targets windows/arm64,linux/amd64
```

打包工具使用 Python 3.9+ 标准库，Go 交叉编译禁用 CGO。每个 ZIP 包含独立二进制、桥接脚本、初始化脚本、Codex plugin 清单、Skill、文档、构建信息和第三方许可证。

在固定目录解压后，macOS/Linux 运行 `sh ./setup.sh`，Windows 运行 `setup.cmd`，然后使用包内 `.mcp.json`。移动目录后重新初始化即可更新绝对路径。

`SHA256SUMS` 记录当前版本发布 ZIP 的校验和，在输出目录可运行 `shasum -a 256 -c SHA256SUMS`。构建依赖见包内 `build-info/go.mod` 和 `go.sum`。打包只包含明确列出的交付文件，用户配对数据与模型存放在本机。

## 验证

```sh
make test             # Go race 检查和 Python 标准库测试
make check            # 加上 Go SDK 端到端集成验证
make verify-packages  # 校验包内容、目标平台、解压初始化及 Go MCP 协议
```

集成验证通过官方 Go MCP 客户端连接编译产物，使用模拟 lux 的 Python 桥接检查 stdio、HTTP 认证、场景修改、渲染和任务轮询。当前开发环境为 macOS arm64，其他平台的二进制已交叉编译，需要对应系统验证实际运行。
