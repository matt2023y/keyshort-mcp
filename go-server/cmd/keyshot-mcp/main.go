package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/bridge"
	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/config"
	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/server"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, os.Args[1:], os.Stdout, os.Stderr); err != nil {
		fmt.Fprintln(os.Stderr, "KeyShot MCP:", err)
		os.Exit(1)
	}
}

func run(ctx context.Context, args []string, stdout, stderr io.Writer) error {
	if len(args) > 0 && args[0] == "setup" {
		flags := flag.NewFlagSet("setup", flag.ContinueOnError)
		flags.SetOutput(stderr)
		output := flags.String("output", ".local/mcp-go.json", "MCP client JSON destination")
		if err := flags.Parse(args[1:]); err != nil {
			if errors.Is(err, flag.ErrHelp) {
				return nil
			}
			return err
		}
		if flags.NArg() > 0 {
			return errors.New("setup takes only --output <path>")
		}
		result, err := config.Setup(*output)
		if err != nil {
			return err
		}
		action := "Preserved"
		if result.Created {
			action = "Created"
		}
		fmt.Fprintf(stdout, "%s config: %s\nMCP client configuration: %s\n", action, result.ConfigPath, result.OutputPath)
		return nil
	}
	action := ""
	if len(args) == 1 && (args[0] == "doctor" || args[0] == "status" || args[0] == "stop") {
		action, args = args[0], nil
	}
	flags := flag.NewFlagSet("keyshot-mcp-go", flag.ContinueOnError)
	flags.SetOutput(stderr)
	httpMode := flags.Bool("http", false, "serve authenticated Streamable HTTP instead of stdio")
	version := flags.Bool("version", false, "print version")
	flags.Usage = func() {
		fmt.Fprintln(stderr, "Usage: keyshot-mcp-go [--http | --version | status | doctor | stop]\n       keyshot-mcp-go setup [--output .local/mcp-go.json]")
		flags.PrintDefaults()
	}
	if err := flags.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return nil
		}
		return err
	}
	if flags.NArg() > 0 {
		return errors.New("unexpected arguments; use --help")
	}
	if *version {
		fmt.Fprintln(stdout, "keyshort-mcp-go "+server.Version)
		return nil
	}
	cfg, err := config.Load()
	if err != nil {
		return fmt.Errorf("%w. Run keyshot-mcp-go setup first", err)
	}
	client := bridge.New(cfg)
	if action != "" {
		if action == "stop" {
			result, err := client.Stop(ctx)
			if err != nil {
				return err
			}
			return json.NewEncoder(stdout).Encode(result)
		}
		result, err := client.Health(ctx)
		if err != nil {
			if evidence := client.UnavailableEvidence(err); evidence != nil {
				_ = json.NewEncoder(stdout).Encode(map[string]any{"error": err.Error(), "diagnostics": evidence})
			}
			return err
		}
		health, ok := result.(map[string]any)
		if !ok || health["bridgeVersion"] == nil || health["stopping"] == true {
			return errors.New("endpoint is not a running KeyShot bridge")
		}
		if action == "doctor" {
			_, err = client.Execute(ctx, "get_scene", map[string]any{"limit": 1})
			if err != nil {
				return fmt.Errorf("HTTP connected but KeyShot scene query failed: %w", err)
			}
			health["sceneRead"] = true
		}
		return json.NewEncoder(stdout).Encode(health)
	}
	if !*httpMode {
		mcpServer, err := server.New(client)
		if err != nil {
			return err
		}
		err = mcpServer.Run(ctx, &mcp.StdioTransport{})
		if ctx.Err() != nil {
			return nil
		}
		return err
	}
	portText := os.Getenv("MCP_PORT")
	if portText == "" {
		portText = "47832"
	}
	port, err := strconv.Atoi(portText)
	if err != nil || port < 1 || port > 65535 {
		return errors.New("invalid MCP_PORT")
	}
	host := os.Getenv("MCP_HOST")
	if host == "" {
		host = "127.0.0.1"
	}
	handler, err := server.HTTPHandler(client, cfg.MCPToken)
	if err != nil {
		return err
	}
	listener, err := net.Listen("tcp", net.JoinHostPort(host, strconv.Itoa(port)))
	if err != nil {
		return err
	}
	defer listener.Close()
	httpServer := &http.Server{Handler: handler, ReadHeaderTimeout: 5 * time.Second, IdleTimeout: 60 * time.Second, BaseContext: func(net.Listener) context.Context { return ctx }}
	done := make(chan struct{})
	defer close(done)
	go func() {
		select {
		case <-ctx.Done():
		case <-done:
			return
		}
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		if httpServer.Shutdown(shutdownCtx) != nil {
			_ = httpServer.Close()
		}
	}()
	fmt.Fprintf(stderr, "KeyShot MCP listening on http://%s/mcp\n", listener.Addr())
	if err := httpServer.Serve(listener); !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}
