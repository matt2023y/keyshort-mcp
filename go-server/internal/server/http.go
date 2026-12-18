package server

import (
	"crypto/subtle"
	"encoding/json"
	"errors"
	"net/http"
	"unicode/utf16"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/bridge"
)

// HTTPHandler implements the existing authenticated, POST-only /mcp endpoint.
// Browser-origin requests are rejected before authentication, matching Node.
func HTTPHandler(client *bridge.Client, token string) (http.Handler, error) {
	if len(utf16.Encode([]rune(token))) < 32 {
		return nil, errors.New("HTTP mode requires mcpToken or MCP_HTTP_TOKEN (at least 32 characters)")
	}
	server, err := New(client)
	if err != nil {
		return nil, err
	}
	transport := mcp.NewStreamableHTTPHandler(func(*http.Request) *mcp.Server { return server }, &mcp.StreamableHTTPOptions{Stateless: true, JSONResponse: true})
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fail := func(status int, message string) {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(status)
			_ = json.NewEncoder(w).Encode(map[string]string{"error": message})
		}
		if r.Header.Get("Origin") != "" {
			fail(http.StatusForbidden, "Browser origins are not supported")
			return
		}
		if subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), []byte("Bearer "+token)) != 1 {
			fail(http.StatusUnauthorized, "Unauthorized")
			return
		}
		if r.URL.RequestURI() != "/mcp" {
			fail(http.StatusNotFound, "Not found")
			return
		}
		if r.Method != http.MethodPost {
			w.Header().Set("Allow", "POST")
			fail(http.StatusMethodNotAllowed, "Stateless transport supports POST only")
			return
		}
		transport.ServeHTTP(w, r)
	}), nil
}
