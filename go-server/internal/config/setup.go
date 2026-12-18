package config

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
)

// SetupResult identifies the shared configuration and the generated MCP client
// configuration. Created is true only when a new shared config was generated.
type SetupResult struct {
	ConfigPath string
	OutputPath string
	Created    bool
}

// Setup writes a Go MCP client entry while preserving shared credentials and
// unrelated MCP servers. An empty output uses .local/mcp-go.json in the cwd.
func Setup(output string) (SetupResult, error) {
	path, err := configPath()
	if err != nil {
		return SetupResult{}, err
	}
	if output == "" {
		output = filepath.Join(".local", "mcp-go.json")
	}
	output, err = filepath.Abs(output)
	if err != nil {
		return SetupResult{}, errors.New("cannot resolve the MCP output path")
	}
	if samePath(path, output) {
		return SetupResult{}, errors.New("MCP output must differ from the shared configuration path")
	}
	stored, exists, err := readObject(path)
	if err != nil {
		return SetupResult{}, fmt.Errorf("cannot read existing shared configuration: %w", err)
	}
	if exists {
		if _, err = parseConfig(stored); err != nil {
			return SetupResult{}, fmt.Errorf("invalid existing shared configuration: %w", err)
		}
	}
	mcp, _, err := readObject(output)
	if err != nil {
		return SetupResult{}, fmt.Errorf("cannot read existing MCP output: %w", err)
	}
	servers := make(map[string]json.RawMessage)
	if raw, ok := mcp["mcpServers"]; ok {
		if json.Unmarshal(raw, &servers) != nil || servers == nil {
			return SetupResult{}, errors.New("existing mcpServers must be a JSON object")
		}
	}
	// Migrate the legacy KeyShot JavaScript entry in this output file.
	delete(servers, "keyshot")
	executable, err := os.Executable()
	if err != nil {
		return SetupResult{}, errors.New("cannot determine the Go executable path")
	}
	executable, err = filepath.Abs(executable)
	if err != nil {
		return SetupResult{}, errors.New("cannot resolve the Go executable path")
	}
	servers["keyshot-go"], err = json.Marshal(map[string]any{
		"command": executable,
		"env":     map[string]string{"KEYSHOT_MCP_CONFIG": path},
	})
	if err != nil {
		return SetupResult{}, errors.New("cannot encode the MCP server configuration")
	}
	mcp["mcpServers"], _ = json.Marshal(servers)
	mcpData, err := json.MarshalIndent(mcp, "", "  ")
	if err != nil {
		return SetupResult{}, errors.New("cannot encode the MCP client configuration")
	}
	if !exists {
		if err := createConfig(path); err != nil {
			return SetupResult{}, err
		}
	}
	if err := writePrivateFile(output, append(mcpData, '\n')); err != nil {
		return SetupResult{}, fmt.Errorf("cannot write MCP client configuration: %w", err)
	}
	return SetupResult{ConfigPath: path, OutputPath: output, Created: !exists}, nil
}

func samePath(first, second string) bool {
	if filepath.Clean(first) == filepath.Clean(second) {
		return true
	}
	a, errA := os.Stat(first)
	b, errB := os.Stat(second)
	if errA == nil && errB == nil && os.SameFile(a, b) {
		return true
	}
	// Resolve parent symlinks too, including when neither output file exists yet.
	firstParent, errA := filepath.EvalSymlinks(filepath.Dir(first))
	secondParent, errB := filepath.EvalSymlinks(filepath.Dir(second))
	return errA == nil && errB == nil && filepath.Join(firstParent, filepath.Base(first)) == filepath.Join(secondParent, filepath.Base(second))
}

func createConfig(path string) error {
	taskHome, err := userHomeDir()
	if err != nil {
		return errors.New("cannot determine the home directory")
	}
	root := filepath.Join(taskHome, "KeyShot-MCP")
	token, err := newToken()
	if err != nil {
		return err
	}
	mcpToken, err := newToken()
	if err != nil {
		return err
	}
	data, err := json.MarshalIndent(map[string]any{
		"bridgeUrl":        defaultBridgeURL,
		"bridgePort":       47831,
		"token":            token,
		"mcpToken":         mcpToken,
		"allowedRoots":     []string{root},
		"requestTimeoutMs": 30000,
	}, "", "  ")
	if err != nil {
		return errors.New("cannot encode the shared configuration")
	}
	if err := os.MkdirAll(root, 0o700); err != nil {
		return errors.New("cannot create the allowed KeyShot directory")
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return errors.New("cannot create the shared configuration directory")
	}
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return errors.New("cannot create the shared configuration; an existing file will not be overwritten")
	}
	_, writeErr := f.Write(append(data, '\n'))
	closeErr := f.Close()
	if writeErr != nil || closeErr != nil {
		return errors.New("cannot write the shared configuration")
	}
	return nil
}

func newToken() (string, error) {
	var bytes [32]byte
	if _, err := rand.Read(bytes[:]); err != nil {
		return "", errors.New("cannot generate authentication credentials")
	}
	return hex.EncodeToString(bytes[:]), nil
}

func writePrivateFile(path string, data []byte) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return errors.New("cannot create the output directory")
	}
	temp, err := os.CreateTemp(filepath.Dir(path), ".mcp-go-*")
	if err != nil {
		return errors.New("cannot create the temporary output file")
	}
	tempPath := temp.Name()
	defer os.Remove(tempPath)
	if _, err := temp.Write(data); err != nil {
		temp.Close()
		return errors.New("cannot write the output file")
	}
	if err := temp.Close(); err != nil {
		return errors.New("cannot close the output file")
	}
	if err := os.Rename(tempPath, path); err != nil {
		return errors.New("cannot replace the output file")
	}
	return nil
}
