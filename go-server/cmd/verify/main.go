// Command verify exercises the compiled MCP server against a real Python HTTP bridge with fake lux.
package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/server"
)

func main() {
	binary := flag.String("binary", "", "Path to compiled Go MCP executable")
	fixture := flag.String("fixture", "", "Path to fake_keyshot.py")
	python := flag.String("python", "python3", "Python interpreter")
	flag.Parse()
	if err := verify(*binary, *fixture, *python); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func verify(binary, fixture, python string) error {
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	directory, err := os.MkdirTemp("", "keyshot-go-verify-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(directory)
	token, mcpToken := strings.Repeat("c", 64), strings.Repeat("d", 64)
	fake := exec.CommandContext(ctx, python, "-S", fixture, directory, token)
	fake.Stderr = os.Stderr
	stdout, err := fake.StdoutPipe()
	if err != nil {
		return err
	}
	if err = fake.Start(); err != nil {
		return err
	}
	defer func() { _ = fake.Process.Kill(); _ = fake.Wait() }()
	line, err := bufio.NewReader(stdout).ReadBytes('\n')
	if err != nil {
		return err
	}
	var address struct{ Port int }
	if err = json.Unmarshal(line, &address); err != nil {
		return err
	}
	bridgeURL := fmt.Sprintf("http://127.0.0.1:%d", address.Port)
	configPath := filepath.Join(directory, "config.json")
	configText, _ := json.Marshal(map[string]any{"bridgeUrl": bridgeURL, "token": token, "mcpToken": mcpToken, "allowedRoots": []string{directory}, "requestTimeoutMs": 3000})
	if err = os.WriteFile(configPath, configText, 0600); err != nil {
		return err
	}
	command := func(args ...string) *exec.Cmd {
		cmd := exec.CommandContext(ctx, binary, args...)
		cmd.Dir = directory
		cmd.Env = append(os.Environ(), "KEYSHOT_MCP_CONFIG="+configPath, "KEYSHOT_BRIDGE_URL="+bridgeURL, "KEYSHOT_BRIDGE_TOKEN="+token, "KEYSHOT_REQUEST_TIMEOUT_MS=3000", "MCP_HTTP_TOKEN="+mcpToken)
		cmd.Stderr = os.Stderr
		return cmd
	}
	setupPath := filepath.Join(directory, "mcp.json")
	if _, err = command("setup", "--output", setupPath).Output(); err != nil {
		return err
	}
	saved, err := os.ReadFile(configPath)
	if err != nil || !bytes.Equal(saved, configText) {
		return fmt.Errorf("setup changed shared configuration")
	}
	setupData, err := os.ReadFile(setupPath)
	if err != nil {
		return err
	}
	var setup struct {
		Servers map[string]struct {
			Command string
			Env     map[string]string
		} `json:"mcpServers"`
	}
	if err = json.Unmarshal(setupData, &setup); err != nil {
		return err
	}
	entry := setup.Servers["keyshot-go"]
	if entry.Command != binary || entry.Env["KEYSHOT_MCP_CONFIG"] != configPath {
		return fmt.Errorf("invalid setup entry")
	}
	fmt.Println("PASS Go setup and configuration preservation")
	doctor, err := command("doctor").Output()
	if err != nil {
		return err
	}
	var health map[string]any
	if err = json.Unmarshal(doctor, &health); err != nil || health["sceneRead"] != true || health["bridgeVersion"] != server.Version {
		return fmt.Errorf("invalid doctor result: %s", doctor)
	}
	fmt.Println("PASS doctor through Python scene queue")

	client := mcp.NewClient(&mcp.Implementation{Name: "go-integration", Version: "1"}, nil)
	session, err := client.Connect(ctx, &mcp.CommandTransport{Command: command()}, nil)
	if err != nil {
		return err
	}
	defer session.Close()
	tools, err := session.ListTools(ctx, nil)
	if err != nil || len(tools.Tools) != 15 {
		return fmt.Errorf("expected 15 tools: %v", err)
	}
	call := func(name string, args map[string]any) (map[string]any, error) {
		result, err := session.CallTool(ctx, &mcp.CallToolParams{Name: name, Arguments: args})
		if err != nil {
			return nil, err
		}
		if result.IsError || len(result.Content) == 0 {
			return nil, fmt.Errorf("%s: %v", name, result.Content)
		}
		content, ok := result.Content[0].(*mcp.TextContent)
		if !ok {
			return nil, fmt.Errorf("%s returned unexpected content", name)
		}
		var value map[string]any
		err = json.Unmarshal([]byte(content.Text), &value)
		return value, err
	}
	scene, err := call("keyshot_get_scene", map[string]any{"limit": 2})
	if err != nil || scene["truncated"] != true {
		return fmt.Errorf("scene: %v %v", scene, err)
	}
	camera, err := call("keyshot_set_camera", map[string]any{"name": " Camera 2 ", "azimuth": 45})
	if err != nil || camera["active"] != "Camera 2" {
		return fmt.Errorf("camera: %v %v", camera, err)
	}
	_, err = call("keyshot_apply_material", map[string]any{"nodeIds": []int{1}, "material": " Glass "})
	if err != nil {
		return err
	}
	scene, err = call("keyshot_get_scene", map[string]any{})
	if err != nil {
		return err
	}
	found := false
	for _, item := range scene["nodes"].([]any) {
		node := item.(map[string]any)
		if node["id"] == float64(1) && node["material"] == "Glass" {
			found = true
		}
	}
	if !found {
		return fmt.Errorf("material change missing")
	}
	result, err := session.CallTool(ctx, &mcp.CallToolParams{Name: "keyshot_render_image", Arguments: map[string]any{"path": filepath.Join(directory, "invalid.png"), "width": -1}})
	if err != nil || !result.IsError {
		return fmt.Errorf("invalid render accepted")
	}
	fmt.Println("PASS stdio, scene edits, materials and input validation")
	render, err := call("keyshot_render_image", map[string]any{"path": filepath.Join(directory, "render.png"), "width": 64, "height": 64})
	if err != nil {
		return err
	}
	for {
		job, err := call("keyshot_get_job", map[string]any{"jobId": render["id"]})
		if err != nil {
			return err
		}
		if job["status"] == "succeeded" {
			break
		}
		if job["status"] != "queued" && job["status"] != "running" {
			return fmt.Errorf("render: %v", job)
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(50 * time.Millisecond):
		}
	}
	if info, err := os.Stat(filepath.Join(directory, "render.png")); err != nil || info.Size() == 0 {
		return fmt.Errorf("render output missing")
	}
	fmt.Println("PASS asynchronous render and job polling")

	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return err
	}
	port := listener.Addr().(*net.TCPAddr).Port
	listener.Close()
	httpServer := command("--http")
	httpServer.Env = append(httpServer.Env, "MCP_HOST=127.0.0.1", fmt.Sprintf("MCP_PORT=%d", port))
	if err = httpServer.Start(); err != nil {
		return err
	}
	defer func() { _ = httpServer.Process.Kill(); _ = httpServer.Wait() }()
	endpoint := fmt.Sprintf("http://127.0.0.1:%d/mcp", port)
	for {
		req, _ := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
		resp, err := http.DefaultClient.Do(req)
		if err == nil {
			resp.Body.Close()
			if resp.StatusCode != 401 {
				return fmt.Errorf("HTTP authentication: %d", resp.StatusCode)
			}
			break
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(25 * time.Millisecond):
		}
	}
	httpClient := mcp.NewClient(&mcp.Implementation{Name: "go-http-integration", Version: "1"}, nil)
	httpSession, err := httpClient.Connect(ctx, &mcp.StreamableClientTransport{Endpoint: endpoint, HTTPClient: &http.Client{Transport: authenticatedTransport{mcpToken}}}, nil)
	if err != nil {
		return err
	}
	defer httpSession.Close()
	tools, err = httpSession.ListTools(ctx, nil)
	if err != nil || len(tools.Tools) != 15 {
		return fmt.Errorf("HTTP tool listing: %v", err)
	}
	result, err = httpSession.CallTool(ctx, &mcp.CallToolParams{Name: "keyshot_status", Arguments: map[string]any{}})
	if err != nil || result.IsError {
		return fmt.Errorf("HTTP tool call: %v", err)
	}
	fmt.Println("PASS authenticated Streamable HTTP")
	return nil
}

type authenticatedTransport struct{ token string }

func (a authenticatedTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	r = r.Clone(r.Context())
	r.Header.Set("Authorization", "Bearer "+a.token)
	return http.DefaultTransport.RoundTrip(r)
}
