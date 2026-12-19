package server

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/bridge"
	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/config"
)

func TestValidationContract(t *testing.T) {
	defs, err := definitions()
	if err != nil {
		t.Fatal(err)
	}
	byName := map[string]definition{}
	for _, d := range defs {
		byName[d.Name] = d
	}
	if len(byName) != 15 {
		t.Fatal("expected 15 tools")
	}
	tests := []struct {
		name, input string
		valid       bool
	}{
		{"keyshot_status", `{}`, true},
		{"keyshot_status", `{"x":1}`, false},
		{"keyshot_status", `null`, false},
		{"keyshot_status", `[]`, false},
		{"keyshot_get_scene", `{"limit":0}`, false},
		{"keyshot_get_scene", `{"limit":5000}`, true},
		{"keyshot_get_scene", `{"limit":"500"}`, false},
		{"keyshot_set_camera", `{"name":" \ufeffCamera 1 \n","lookAt":[1,2,3]}`, true},
		{"keyshot_set_camera", `{"name":" \ufeff "}`, false},
		{"keyshot_set_camera", `{"distance":0}`, false},
		{"keyshot_set_camera", `{"lookAt":[1,2]}`, false},
		{"keyshot_set_camera", `{"lookAt":[1,2,3,4]}`, false},
		{"keyshot_set_camera", `{"lookAt":[1,"2",3]}`, false},
		{"keyshot_set_environment", `{"rotation":360}`, false},
		{"keyshot_set_environment", `{"background":[0,128,255]}`, true},
		{"keyshot_set_environment", `{"background":[0,128.5,255]}`, false},
		{"keyshot_set_environment", `{"background":[0,128,256]}`, false},
		{"keyshot_apply_material", `{"nodeIds":[0],"material":" Glass "}`, true},
		{"keyshot_apply_material", `{"nodeIds":[9007199254740992],"material":"Glass"}`, false},
		{"keyshot_apply_material", `{"nodeIds":[],"material":"Glass"}`, false},
		{"keyshot_set_visibility", `{"nodeIds":[1]}`, false},
		{"keyshot_render_image", `{"path":"/tmp/image.png","width":16}`, true},
		{"keyshot_render_image", `{"path":"/tmp/image.png","width":15}`, false},
		{"keyshot_render_image", `{"path":"/tmp/image.png","overwrite":null}`, false},
		{"keyshot_get_job", `{"jobId":"00000000-0000-0000-0000-000000000000"}`, true},
		{"keyshot_get_job", `{"jobId":"e4d398e0-4c07-0f7d-89f3-85a022c31884"}`, false},
		{"keyshot_get_job", `{"jobId":"../../health"}`, false},
		{"keyshot_list_materials", `{"source":"unknown"}`, false},
	}
	for _, test := range tests {
		t.Run(test.name+test.input, func(t *testing.T) {
			_, err := byName[test.name].validate(json.RawMessage(test.input))
			if (err == nil) != test.valid {
				t.Fatalf("valid=%v err=%v", test.valid, err)
			}
		})
	}
	args, err := byName["keyshot_render_image"].validate(json.RawMessage(`{"path":" /tmp/image.png "}`))
	if err != nil {
		t.Fatal(err)
	}
	expected := map[string]any{"path": " /tmp/image.png ", "width": float64(1920), "height": float64(1080), "samples": float64(64), "alpha": false, "overwrite": false}
	if !reflect.DeepEqual(args, expected) {
		t.Fatalf("defaults/path mismatch: %#v", args)
	}
	args, err = byName["keyshot_apply_material"].validate(json.RawMessage(`{"nodeIds":[1],"material":" \ufeffGlass  "}`))
	if err != nil || args["material"] != "Glass" {
		t.Fatalf("trim mismatch: %v %v", args, err)
	}
	raw, _ := json.Marshal(map[string]any{"name": strings.Repeat("😀", 257)})
	if _, err := byName["keyshot_set_camera"].validate(raw); err == nil {
		t.Fatal("must preserve JS UTF16 length limit")
	}
}

func TestOfficialClientCallsAndValidationBeforeBridge(t *testing.T) {
	var calls atomic.Int32
	mock := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if r.URL.Path == "/health" {
			_, _ = w.Write([]byte(`{"version":"0.1.0"}`))
			return
		}
		if r.Method == http.MethodPost {
			var body map[string]any
			_ = json.NewDecoder(r.Body).Decode(&body)
			if body["operation"] != "render_image" {
				t.Errorf("operation=%v", body["operation"])
			}
			args := body["args"].(map[string]any)
			if args["width"] != float64(1920) || args["overwrite"] != false {
				t.Errorf("missing defaults: %v", args)
			}
		}
		_, _ = w.Write([]byte(`{"id":"e4d398e0-4c07-4f7d-89f3-85a022c31884","operation":"render_image","status":"queued"}`))
	}))
	defer mock.Close()
	srv, err := New(bridge.New(config.Config{BridgeURL: mock.URL, Token: strings.Repeat("a", 64), RequestTimeout: time.Second}))
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	serverTransport, clientTransport := mcp.NewInMemoryTransports()
	serverSession, err := srv.Connect(ctx, serverTransport, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer serverSession.Close()
	client := mcp.NewClient(&mcp.Implementation{Name: "test", Version: "1"}, nil)
	session, err := client.Connect(ctx, clientTransport, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer session.Close()
	listed, err := session.ListTools(ctx, nil)
	if err != nil || len(listed.Tools) != 15 {
		t.Fatalf("tools=%v err=%v", listed, err)
	}
	result, err := session.CallTool(ctx, &mcp.CallToolParams{Name: "keyshot_render_image", Arguments: map[string]any{"path": "/tmp/image.png"}})
	if err != nil || result.IsError || !strings.Contains(result.Content[0].(*mcp.TextContent).Text, "queued") {
		t.Fatalf("result=%v err=%v", result, err)
	}
	result, err = session.CallTool(ctx, &mcp.CallToolParams{Name: "keyshot_render_image", Arguments: map[string]any{"path": "/tmp/image.png", "width": -1}})
	if err != nil || !result.IsError {
		t.Fatalf("invalid result=%v err=%v", result, err)
	}
	if calls.Load() != 1 {
		t.Fatalf("invalid args reached bridge or render polled: %d requests", calls.Load())
	}
}

func TestNativeJobErrorDetailsReachMCP(t *testing.T) {
	mock := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"id":"e4d398e0-4c07-4f7d-89f3-85a022c31884","operation":"import_model","status":"failed","error":"Native failure","errorType":"RuntimeError","diagnostics":{"nativeLogLines":["GPU error"]}}`))
	}))
	defer mock.Close()
	srv, err := New(bridge.New(config.Config{BridgeURL: mock.URL, Token: strings.Repeat("a", 64), RequestTimeout: time.Second}))
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	serverTransport, clientTransport := mcp.NewInMemoryTransports()
	serverSession, err := srv.Connect(ctx, serverTransport, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer serverSession.Close()
	client := mcp.NewClient(&mcp.Implementation{Name: "test", Version: "1"}, nil)
	session, err := client.Connect(ctx, clientTransport, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer session.Close()
	result, err := session.CallTool(ctx, &mcp.CallToolParams{Name: "keyshot_import_model", Arguments: map[string]any{"path": "/tmp/model.obj"}})
	if err != nil || !result.IsError {
		t.Fatalf("result=%v err=%v", result, err)
	}
	var failure map[string]any
	if err := json.Unmarshal([]byte(result.Content[0].(*mcp.TextContent).Text), &failure); err != nil {
		t.Fatal(err)
	}
	job, ok := failure["job"].(map[string]any)
	if !ok || job["errorType"] != "RuntimeError" || !strings.Contains(result.Content[0].(*mcp.TextContent).Text, "GPU error") {
		t.Fatalf("missing native diagnostics: %v", failure)
	}
}

type authenticatedTransport struct{ token string }

func (a authenticatedTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	r = r.Clone(r.Context())
	r.Header.Set("Authorization", "Bearer "+a.token)
	return http.DefaultTransport.RoundTrip(r)
}

func TestStatelessHTTPAuthorizationAndOfficialClient(t *testing.T) {
	token := strings.Repeat("b", 64)
	mock := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { _, _ = w.Write([]byte(`{"version":"0.1.0"}`)) }))
	defer mock.Close()
	bc := bridge.New(config.Config{BridgeURL: mock.URL, Token: strings.Repeat("a", 64), RequestTimeout: time.Second})
	if _, err := HTTPHandler(bc, "short"); err == nil {
		t.Fatal("weak HTTP token accepted")
	}
	handler, err := HTTPHandler(bc, token)
	if err != nil {
		t.Fatal(err)
	}
	srv := httptest.NewServer(handler)
	defer srv.Close()
	for _, test := range []struct {
		method, path, auth, origin string
		want                       int
	}{
		{"POST", "/mcp", "", "", 401},
		{"POST", "/mcp", "Bearer " + token, "https://example.com", 403},
		{"GET", "/mcp", "Bearer " + token, "", 405},
		{"POST", "/mcp?x=1", "Bearer " + token, "", 404},
		{"POST", "/other", "Bearer " + token, "", 404},
	} {
		req, _ := http.NewRequest(test.method, srv.URL+test.path, nil)
		req.Header.Set("Authorization", test.auth)
		req.Header.Set("Origin", test.origin)
		response, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		_, _ = io.Copy(io.Discard, response.Body)
		response.Body.Close()
		if response.StatusCode != test.want {
			t.Fatalf("%s %s: %d != %d", test.method, test.path, response.StatusCode, test.want)
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	client := mcp.NewClient(&mcp.Implementation{Name: "http-test", Version: "1"}, nil)
	session, err := client.Connect(ctx, &mcp.StreamableClientTransport{Endpoint: srv.URL + "/mcp", HTTPClient: &http.Client{Transport: authenticatedTransport{token}}}, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer session.Close()
	listed, err := session.ListTools(ctx, nil)
	if err != nil || len(listed.Tools) != 15 {
		t.Fatalf("tools=%v err=%v", listed, err)
	}
	result, err := session.CallTool(ctx, &mcp.CallToolParams{Name: "keyshot_status", Arguments: map[string]any{}})
	if err != nil || result.IsError {
		t.Fatalf("result=%v err=%v", result, err)
	}
}
