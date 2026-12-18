package config

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

const testToken = "0123456789abcdef0123456789abcdef"

func isolate(t *testing.T) (string, string) {
	t.Helper()
	taskHome := t.TempDir()
	previousHomeDir := userHomeDir
	userHomeDir = func() (string, error) { return taskHome, nil }
	t.Cleanup(func() { userHomeDir = previousHomeDir })
	path := filepath.Join(taskHome, ".config", "keyshot-mcp", "config.json")
	t.Setenv("KEYSHOT_MCP_CONFIG", path)
	for _, name := range []string{"KEYSHOT_BRIDGE_URL", "KEYSHOT_BRIDGE_TOKEN", "MCP_HTTP_TOKEN", "KEYSHOT_REQUEST_TIMEOUT_MS"} {
		t.Setenv(name, "")
	}
	return taskHome, path
}

func writeJSON(t *testing.T, path string, value any) {
	t.Helper()
	data, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, data, 0o600); err != nil {
		t.Fatal(err)
	}
}

func TestLoadDefaultsAndEnvironmentOverrides(t *testing.T) {
	_, path := isolate(t)
	writeJSON(t, path, map[string]any{"token": testToken, "unknown": true})
	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.BridgeURL != defaultBridgeURL || cfg.Token != testToken || cfg.MCPToken != "" || cfg.RequestTimeout != 30*time.Second {
		t.Fatal("default settings did not match the shared configuration format")
	}
	t.Setenv("KEYSHOT_BRIDGE_URL", "https://localhost:47832/")
	t.Setenv("KEYSHOT_BRIDGE_TOKEN", strings.Repeat("a", 64))
	t.Setenv("MCP_HTTP_TOKEN", strings.Repeat("b", 64))
	t.Setenv("KEYSHOT_REQUEST_TIMEOUT_MS", "42000")
	cfg, err = Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.BridgeURL != "https://localhost:47832" || cfg.Token != strings.Repeat("a", 64) || cfg.MCPToken != strings.Repeat("b", 64) || cfg.RequestTimeout != 42*time.Second {
		t.Fatal("environment overrides did not take priority")
	}
}

func TestLoadEnvironmentWithoutFile(t *testing.T) {
	isolate(t)
	t.Setenv("KEYSHOT_BRIDGE_TOKEN", testToken)
	if _, err := Load(); err != nil {
		t.Fatal(err)
	}
}

func TestLoadTokenLengthMatchesJavaScriptUTF16(t *testing.T) {
	_, path := isolate(t)
	writeJSON(t, path, map[string]any{"token": strings.Repeat("\U0001F511", 16), "mcpToken": strings.Repeat("\U0001F510", 16)})
	if _, err := Load(); err != nil {
		t.Fatal("tokens with 32 UTF-16 code units should match the JavaScript server validation")
	}
}

func TestLoadRejectsUnsafeOriginsAndKeepsSecretsOutOfErrors(t *testing.T) {
	_, path := isolate(t)
	for _, origin := range []string{
		"file:///tmp/socket", "http://user:private-password@localhost", "http://localhost/path",
		"http://localhost?token=private-password", "http://localhost#private-password", "http://localhost?",
		"http:///path", "localhost:47831", "http://localhost:99999", "http://localhost/%2F",
	} {
		t.Run(origin, func(t *testing.T) {
			writeJSON(t, path, map[string]any{"token": testToken, "bridgeUrl": origin})
			_, err := Load()
			if err == nil {
				t.Fatal("unsafe bridge origin accepted")
			}
			if strings.Contains(err.Error(), "private-password") || strings.Contains(err.Error(), testToken) {
				t.Fatal("configuration error exposed credentials")
			}
		})
	}
	for _, origin := range []string{"http://127.0.0.1:47831", "https://localhost/", "http://[::1]:47831/"} {
		writeJSON(t, path, map[string]any{"token": testToken, "bridgeUrl": origin})
		if _, err := Load(); err != nil {
			t.Fatalf("valid origin rejected: %s", origin)
		}
	}
}

func TestLoadValidatesTypesTokensAndTimeouts(t *testing.T) {
	_, path := isolate(t)
	for _, tc := range []struct {
		name  string
		field string
		value any
	}{
		{"short token", "token", "private-token"},
		{"null token", "token", nil},
		{"number token", "token", 1234},
		{"short HTTP token", "mcpToken", "private-token"},
		{"null HTTP token", "mcpToken", nil},
		{"null origin", "bridgeUrl", nil},
		{"low timeout", "requestTimeoutMs", 999},
		{"high timeout", "requestTimeoutMs", 300001},
		{"fractional timeout", "requestTimeoutMs", 1000.5},
		{"null timeout", "requestTimeoutMs", nil},
		{"NaN timeout", "requestTimeoutMs", "NaN"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			value := map[string]any{"token": testToken}
			value[tc.field] = tc.value
			writeJSON(t, path, value)
			_, err := Load()
			if err == nil {
				t.Fatal("invalid setting accepted")
			}
			if strings.Contains(err.Error(), "private-token") || strings.Contains(err.Error(), testToken) {
				t.Fatal("configuration error exposed credentials")
			}
		})
	}
	for _, ms := range []any{1000, 300000, "30000", json.Number("3e4")} {
		writeJSON(t, path, map[string]any{"token": testToken, "requestTimeoutMs": ms})
		if _, err := Load(); err != nil {
			t.Fatal("valid request timeout rejected")
		}
	}
}

func TestSetupCreatesPrivateSharedConfigAndAbsoluteCommand(t *testing.T) {
	taskHome, path := isolate(t)
	output := filepath.Join(taskHome, "client", "mcp.json")
	result, err := Setup(output)
	if err != nil {
		t.Fatal(err)
	}
	if !result.Created || result.ConfigPath != path || result.OutputPath != output {
		t.Fatalf("unexpected setup result: %+v", result)
	}
	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if len(cfg.Token) != 64 || len(cfg.MCPToken) != 64 || cfg.Token == cfg.MCPToken {
		t.Fatal("setup did not create separate 32-byte random tokens")
	}
	stored, _, err := readObject(path)
	if err != nil {
		t.Fatal(err)
	}
	var roots []string
	if err := json.Unmarshal(stored["allowedRoots"], &roots); err != nil || len(roots) != 1 || roots[0] != filepath.Join(taskHome, "KeyShot-MCP") {
		t.Fatal("unexpected allowed roots")
	}
	if stat, err := os.Stat(roots[0]); err != nil || !stat.IsDir() {
		t.Fatal("allowed root was not created")
	}
	var mcp struct {
		Servers map[string]struct {
			Command string            `json:"command"`
			Env     map[string]string `json:"env"`
		} `json:"mcpServers"`
	}
	data, err := os.ReadFile(output)
	if err != nil || json.Unmarshal(data, &mcp) != nil {
		t.Fatal("MCP output is unreadable")
	}
	entry, ok := mcp.Servers["keyshot-go"]
	if !ok || !filepath.IsAbs(entry.Command) || entry.Env["KEYSHOT_MCP_CONFIG"] != path {
		t.Fatal("MCP output does not contain an absolute Go server configuration")
	}
	if runtime.GOOS != "windows" {
		for _, check := range []struct {
			path string
			mode os.FileMode
		}{{path, 0o600}, {filepath.Dir(path), 0o700}, {output, 0o600}} {
			info, err := os.Stat(check.path)
			if err != nil || info.Mode().Perm() != check.mode {
				t.Fatalf("incorrect permissions for %s", check.path)
			}
		}
	}
}

func TestSetupPreservesExistingConfigAndOtherServers(t *testing.T) {
	taskHome, path := isolate(t)
	output := filepath.Join(taskHome, "mcp.json")
	original := []byte("{\n  \"token\": \"" + testToken + "\",\n  \"unknown\": {\"n\": 9007199254740993}\n}\n")
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, original, 0o600); err != nil {
		t.Fatal(err)
	}
	writeJSON(t, output, map[string]any{
		"custom": json.Number("9007199254740993"),
		"mcpServers": map[string]any{
			"keyshot": map[string]any{"command": "node", "args": []string{"server.mjs"}},
			"other":   map[string]any{"command": "unrelated"},
		},
	})
	for i := 0; i < 2; i++ {
		result, err := Setup(output)
		if err != nil {
			t.Fatal(err)
		}
		if result.Created {
			t.Fatal("setup replaced existing configuration")
		}
		actual, _ := os.ReadFile(path)
		if !bytes.Equal(actual, original) {
			t.Fatal("setup changed existing configuration bytes")
		}
		mcp, _, err := readObject(output)
		if err != nil || string(mcp["custom"]) != "9007199254740993" {
			t.Fatal("setup lost another top-level MCP field")
		}
		var servers map[string]json.RawMessage
		if json.Unmarshal(mcp["mcpServers"], &servers) != nil || len(servers) != 2 || servers["keyshot"] != nil || !bytes.Contains(servers["other"], []byte("unrelated")) {
			t.Fatal("setup lost an unrelated MCP server")
		}
	}
}

func TestSetupRejectsMalformedFilesWithoutOverwriting(t *testing.T) {
	for _, target := range []string{"config", "output"} {
		for _, invalid := range []string{"{bad JSON", "null", "[]"} {
			t.Run(target+invalid, func(t *testing.T) {
				taskHome, path := isolate(t)
				output := filepath.Join(taskHome, "mcp.json")
				badPath := path
				if target == "output" {
					badPath = output
				}
				if err := os.MkdirAll(filepath.Dir(badPath), 0o700); err != nil {
					t.Fatal(err)
				}
				if err := os.WriteFile(badPath, []byte(invalid), 0o600); err != nil {
					t.Fatal(err)
				}
				if _, err := Setup(output); err == nil {
					t.Fatal("setup accepted invalid JSON")
				}
				actual, _ := os.ReadFile(badPath)
				if string(actual) != invalid {
					t.Fatal("setup changed malformed existing file")
				}
				if target == "output" {
					if _, err := os.Stat(path); !os.IsNotExist(err) {
						t.Fatal("setup created a config before rejecting invalid output")
					}
				}
			})
		}
	}
}

func TestSetupRejectsConfigPathAsOutput(t *testing.T) {
	_, path := isolate(t)
	if _, err := Setup(path); err == nil {
		t.Fatal("setup accepted its config path as output")
	}
	writeJSON(t, path, map[string]any{"token": testToken})
	link := filepath.Join(filepath.Dir(path), "alias.json")
	if err := os.Symlink(path, link); err != nil {
		t.Skip("symlinks unavailable")
	}
	if _, err := Setup(link); err == nil {
		t.Fatal("setup accepted a config symlink as output")
	}
}

func TestSetupDefaultOutput(t *testing.T) {
	taskHome, _ := isolate(t)
	t.Chdir(taskHome)
	result, err := Setup("")
	if err != nil {
		t.Fatal(err)
	}
	if result.OutputPath != filepath.Join(taskHome, ".local", "mcp-go.json") {
		t.Fatal("default output should be .local/mcp-go.json")
	}
	if _, err := os.Stat(filepath.Join(taskHome, ".mcp.json")); !os.IsNotExist(err) {
		t.Fatal("setup touched an unrelated project configuration")
	}
}
