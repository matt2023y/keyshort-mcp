// Package config shares configuration with the existing JavaScript server and
// the Python bridge hosted by KeyShot.
package config

import (
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"
)

const defaultBridgeURL = "http://127.0.0.1:47831"

var userHomeDir = os.UserHomeDir

// Config contains only the settings used by the MCP server. Additional fields
// such as allowedRoots belong to the bridge and are left untouched.
type Config struct {
	Path           string
	BridgeURL      string
	Token          string
	MCPToken       string
	RequestTimeout time.Duration
}

// Load reads the shared JSON configuration, then applies environment overrides.
// A missing file is allowed when the required token is supplied via environment.
func Load() (Config, error) {
	path, err := configPath()
	if err != nil {
		return Config{}, err
	}
	stored, _, err := readObject(path)
	if err != nil {
		return Config{}, fmt.Errorf("cannot read KeyShot configuration: %w", err)
	}
	for env, field := range map[string]string{
		"KEYSHOT_BRIDGE_URL":         "bridgeUrl",
		"KEYSHOT_BRIDGE_TOKEN":       "token",
		"MCP_HTTP_TOKEN":             "mcpToken",
		"KEYSHOT_REQUEST_TIMEOUT_MS": "requestTimeoutMs",
	} {
		if value := os.Getenv(env); value != "" {
			stored[field], _ = json.Marshal(value)
		}
	}
	cfg, err := parseConfig(stored)
	if err == nil {
		cfg.Path = path
	}
	return cfg, err
}

func configPath() (string, error) {
	path, exists := os.LookupEnv("KEYSHOT_MCP_CONFIG")
	if !exists {
		taskHome, err := userHomeDir()
		if err != nil {
			return "", errors.New("cannot determine the home directory")
		}
		path = filepath.Join(taskHome, ".config", "keyshot-mcp", "config.json")
	}
	if path == "" {
		return "", errors.New("KEYSHOT_MCP_CONFIG must not be empty")
	}
	abs, err := filepath.Abs(path)
	if err != nil {
		return "", errors.New("cannot resolve the configuration path")
	}
	return abs, nil
}

func readObject(path string) (map[string]json.RawMessage, bool, error) {
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return make(map[string]json.RawMessage), false, nil
	}
	if err != nil {
		return nil, false, errors.New("file cannot be read")
	}
	var object map[string]json.RawMessage
	if err := json.Unmarshal(data, &object); err != nil || object == nil {
		return nil, true, errors.New("file must contain a valid JSON object")
	}
	return object, true, nil
}

func stringField(stored map[string]json.RawMessage, field, fallback string) (string, error) {
	raw, exists := stored[field]
	if !exists {
		return fallback, nil
	}
	var value string
	if string(raw) == "null" || json.Unmarshal(raw, &value) != nil {
		return "", fmt.Errorf("%s must be a string", field)
	}
	return value, nil
}

func parseConfig(stored map[string]json.RawMessage) (Config, error) {
	cfg := Config{RequestTimeout: 30 * time.Second}
	var err error
	cfg.BridgeURL, err = stringField(stored, "bridgeUrl", defaultBridgeURL)
	if err != nil {
		return Config{}, err
	}
	parsed, err := url.Parse(cfg.BridgeURL)
	if err != nil || parsed.Host == "" || parsed.Opaque != "" ||
		(parsed.Scheme != "http" && parsed.Scheme != "https") ||
		parsed.User != nil || parsed.RawQuery != "" || parsed.ForceQuery || parsed.Fragment != "" ||
		(parsed.Path != "" && parsed.Path != "/") || parsed.RawPath != "" {
		return Config{}, errors.New("bridgeUrl must be an HTTP(S) origin without credentials, query or path")
	}
	if parsed.Hostname() == "" {
		return Config{}, errors.New("bridgeUrl must include a host")
	}
	if port := parsed.Port(); port != "" {
		n, err := strconv.Atoi(port)
		if err != nil || n < 1 || n > 65535 {
			return Config{}, errors.New("bridgeUrl has an invalid port")
		}
	}
	cfg.BridgeURL = parsed.Scheme + "://" + parsed.Host
	cfg.Token, err = stringField(stored, "token", "")
	if err != nil {
		return Config{}, err
	}
	if len(utf16.Encode([]rune(cfg.Token))) < 32 {
		return Config{}, errors.New("token must contain at least 32 characters; run setup first")
	}
	cfg.MCPToken, err = stringField(stored, "mcpToken", "")
	if err != nil {
		return Config{}, err
	}
	if _, exists := stored["mcpToken"]; exists && len(utf16.Encode([]rune(cfg.MCPToken))) < 32 {
		return Config{}, errors.New("mcpToken must contain at least 32 characters")
	}
	if raw, exists := stored["requestTimeoutMs"]; exists {
		value := string(raw)
		if strings.HasPrefix(value, "\"") {
			if json.Unmarshal(raw, &value) != nil {
				return Config{}, errors.New("requestTimeoutMs must be an integer from 1000 to 300000")
			}
		}
		ms, err := strconv.ParseFloat(strings.TrimSpace(value), 64)
		if err != nil || math.IsNaN(ms) || math.IsInf(ms, 0) || math.Trunc(ms) != ms || ms < 1000 || ms > 300000 {
			return Config{}, errors.New("requestTimeoutMs must be an integer from 1000 to 300000")
		}
		cfg.RequestTimeout = time.Duration(ms) * time.Millisecond
	}
	return cfg, nil
}
