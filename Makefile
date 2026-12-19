.PHONY: help install setup build start http test check doctor status stop bridge-stop bridge-test go-build go-setup go-start go-http go-test go-check check-all package package-go package-all verify-go verify-packages lan-pack lan-check lan-connect lan-background windows-test crash-report skill-install

GO ?= go
UPX_BIN ?= upx
# Keep Homebrew and the standard Go installer available to non-login shells.
ifeq ($(shell uname -s),Darwin)
export PATH := $(PATH):/opt/homebrew/bin:/usr/local/bin:/usr/local/go/bin
endif
PYTHON ?= python3
PWSH ?= pwsh
GO_BINARY := dist/go/keyshot-mcp-go$(shell $(GO) env GOEXE 2>/dev/null)
CODEX_SKILLS_DIR ?= $(if $(CODEX_HOME),$(CODEX_HOME),$(HOME)/.codex)/skills

help:
	@echo "install         下载 Go 模块依赖"
	@echo "build / setup   编译 Go MCP 并生成客户端配置"
	@echo "start / http    启动 stdio / Streamable HTTP MCP"
	@echo "test / check    Go、Python 测试 / 构建和协议集成验证"
	@echo "status / doctor / stop  健康检查 / 场景读取 / 停止桥接"
	@echo "bridge-test     禁用 site-packages 测试 Python 桥接"
	@echo "windows-test    PowerShell 安装、崩溃诊断与防火墙模拟测试"
	@echo "crash-report    在 Windows KeyShot 主机生成本地崩溃报告"
	@echo "lan-pack        KS_HOST=Windows地址，可选 KS_CLIENT、KS_PORT、KS_IDLE、KS_OUTPUT"
	@echo "bridge-script   生成同机/异机通用的单文件桥接脚本"
	@echo "lan-check / lan-connect  测试连接 / 验证后更新客户端地址"
	@echo "skill-install   安装或更新本机 Codex KeyShot MCP Skill"
	@echo "package         打包本机 Go 版本"
	@echo "package-all     打包 macOS/Windows/Linux Go 版本"
	@echo "verify-packages 校验压缩包、平台及解压后的接入流程"

install:
	$(GO) -C go-server mod download
build go-build:
	GO="$(GO)" UPX_BIN="$(UPX_BIN)" $(PYTHON) packaging/package.py --binary "$(abspath $(GO_BINARY))"
setup go-setup: build
	"$(GO_BINARY)" setup --output .mcp.json
	"$(GO_BINARY)" setup --output .local/mcp-go.json
start go-start: build
	"$(GO_BINARY)"
http go-http: build
	"$(GO_BINARY)" --http
doctor status: build
	"$(GO_BINARY)" $@
bridge-stop stop: build
	"$(GO_BINARY)" stop
bridge-test:
	$(PYTHON) -S -m unittest discover -s tests -p 'test_*.py' -v
go-test:
	$(GO) -C go-server test -race ./...
test: go-test bridge-test
verify-go: build
	$(GO) -C go-server run ./cmd/verify --binary "$(abspath $(GO_BINARY))" --fixture "$(CURDIR)/tests/fake_keyshot.py" --python "$(PYTHON)"
go-check: go-test verify-go
check check-all: go-check bridge-test
package package-go:
	GO="$(GO)" UPX_BIN="$(UPX_BIN)" $(PYTHON) packaging/package.py
package-all:
	GO="$(GO)" UPX_BIN="$(UPX_BIN)" $(PYTHON) packaging/package.py --all-platforms
verify-packages:
	GO="$(GO)" UPX_BIN="$(UPX_BIN)" $(PYTHON) packaging/verify_archives.py
lan-pack lan-check lan-connect lan-background:
	$(PYTHON) scripts/lan-http.py $(@:lan-%=%)
.PHONY: bridge-script
bridge-script: lan-background
crash-report:
	"$(PWSH)" -NoProfile -File scripts/windows/keyshot.ps1 crash
windows-test:
	"$(PWSH)" -NoProfile -File tests/windows.ps1
skill-install:
	$(PYTHON) scripts/install-skill.py --dest "$(CODEX_SKILLS_DIR)/keyshot-mcp"
