# Go MCP Server 与编译包

`go-server/` 使用官方 `modelcontextprotocol/go-sdk`，提供 15 个 MCP 工具。KeyShot 内部运行 `bridge/keyshot_bridge.py`，使用标准库和内置 lux。

## 从源码运行

需要 Go 1.25+。在项目根目录运行

```sh
make install
make setup
```

macOS 构建会查找 PATH 中的 Go、UPX，并兼容 Homebrew 的 /opt/homebrew/bin、/usr/local/bin 及 Go 的 /usr/local/go/bin 安装路径。也可执行 `make package-all GO=/opt/homebrew/bin/go UPX_BIN=/opt/homebrew/bin/upx` 显式指定工具。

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

按照运行 Go MCP Server 的电脑选择包。

| ZIP 后缀 | 目标平台 | 初始化命令 |
| --- | --- | --- |
| darwin-arm64 | macOS Apple Silicon（M 系列） | `sh ./scripts/setup.sh` |
| darwin-amd64 | macOS Intel | `sh ./scripts/setup.sh` |
| windows-amd64 | Windows Intel/AMD 64 位 | `scripts\setup.cmd` |
| linux-amd64 | Linux Intel/AMD 64 位 | `sh ./scripts/setup.sh` |
| linux-arm64 | Linux ARM64 | `sh ./scripts/setup.sh` |
| KeyShot-LAN | Windows KeyShot 局域网桥接 | `.\keyshot.ps1 install` |

打包输出 ZIP 和公共发行包的 SHA256SUMS。平台说明和发布记录保存在项目文档中。

可指定其他 Go 目标

```sh
python3 packaging/package.py --targets windows/arm64,linux/amd64
```

打包工具使用 Python 3.9+ 标准库，Go 交叉编译禁用 CGO。每个 ZIP 包含独立二进制、桥接脚本、初始化和局域网管理脚本、Codex plugin 清单、MCP 配置模板、独立可用的 Skill、平台版本元数据和第三方许可证。

编译统一使用 `-trimpath -ldflags="-s -w -buildid="`。Windows 和 Linux 二进制使用 `upx --best --lzma` 压缩，并通过 `upx -t` 校验，构建机需安装 UPX（可用 make 的 UPX_BIN 变量指定路径）。macOS 产物保留 Go 精简编译结果，UPX 5.3.1 拒绝这两个 Mach-O 目标。压缩方式、压缩前后大小及 UPX 版本记录于 `build-info.json`。验证时解压副本检查 Go 构建元数据，原发行二进制用于本机启动测试。

第三方依赖的名称、版本及完整许可声明集中在 `THIRD_PARTY_LICENSES.txt`。

在固定目录解压后，macOS/Linux 运行 `sh ./scripts/setup.sh`，Windows 运行 `scripts\setup.cmd`，然后使用包内 `.mcp.json`。移动目录后重新初始化即可更新绝对路径。

`SHA256SUMS` 记录当前版本发布 ZIP 的校验和，在输出目录可运行 `shasum -a 256 -c SHA256SUMS`。平台版本信息见包内 `build-info.json`，源码依赖清单保存在项目中。打包只包含明确列出的交付文件，用户配对数据与模型存放在本机。

## 验证

```sh
make test             # Go race 检查和 Python 标准库测试
make check            # 加上 Go SDK 端到端集成验证
make verify-packages  # 校验包内容、目标平台、解压初始化及 Go MCP 协议
```

集成验证通过官方 Go MCP 客户端连接编译产物，使用模拟 lux 的 Python 桥接检查 stdio、HTTP 认证、场景修改、渲染和任务轮询。当前开发环境为 macOS arm64，其他平台的二进制已交叉编译，需要对应系统验证实际运行。
