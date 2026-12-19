package bridge

import (
	"context"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/config"
)

const testID = "e4d398e0-4c07-4f7d-89f3-85a022c31884"

func testClient(t *testing.T, handler http.HandlerFunc) *Client {
	t.Helper()
	s := httptest.NewServer(handler)
	t.Cleanup(s.Close)
	c := New(config.Config{BridgeURL: s.URL, Token: strings.Repeat("a", 64), RequestTimeout: time.Second})
	c.pollInterval = time.Millisecond
	c.retryDelay = time.Millisecond
	return c
}

func writeJob(w http.ResponseWriter, status string) {
	_ = json.NewEncoder(w).Encode(Job{"id": testID, "operation": "set_visibility", "status": status, "result": map[string]bool{"ok": true}, "extension": 123})
}

func TestUnavailableEvidencePreservesObservedJobAndLocalJournal(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/health" {
			_ = json.NewEncoder(w).Encode(map[string]any{"dispatchState": "busy", "timerTicks": 12})
			return
		}
		writeJob(w, "running")
	}))
	defer server.Close()
	configPath := filepath.Join(t.TempDir(), "config.json")
	journal := `{"pid":123,"job":{"id":"` + testID + `","status":"running","context":{"renderEngine":{"mode":"gpu"}}}}`
	if err := os.WriteFile(filepath.Join(filepath.Dir(configPath), "config.job.json"), []byte(journal), 0600); err != nil {
		t.Fatal(err)
	}
	client := New(config.Config{BridgeURL: server.URL, Path: configPath, Token: strings.Repeat("a", 64), RequestTimeout: time.Second})
	client.retryDelay = time.Millisecond
	if _, err := client.Health(context.Background()); err != nil {
		t.Fatal(err)
	}
	if _, err := client.GetJob(context.Background(), testID); err != nil {
		t.Fatal(err)
	}
	server.Close()
	_, err := client.Health(context.Background())
	evidence := client.UnavailableEvidence(err)
	if err == nil || evidence["processState"] != "unknown" || evidence["lastObservedHealth"] == nil || evidence["lastObservedJob"] == nil || evidence["localJobJournal"] == nil {
		t.Fatalf("missing evidence: err=%v evidence=%v", err, evidence)
	}
	client.config.BridgeURL = "http://192.168.1.1:47831"
	if remote := client.UnavailableEvidence(err); remote["localJobJournal"] != nil {
		t.Fatalf("remote error was associated with local files: %v", remote)
	}
}

func TestExecutePreservesPollingErrorAndNeverResubmits(t *testing.T) {
	var submissions atomic.Int32
	c := testClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer "+strings.Repeat("a", 64) {
			t.Error("missing bridge authorization")
		}
		if r.Method == http.MethodPost {
			submissions.Add(1)
			writeJob(w, "queued")
			return
		}
		w.WriteHeader(503)
		_, _ = w.Write([]byte(`{"error":"Temporary failure"}`))
	})
	_, err := c.Execute(context.Background(), "set_visibility", map[string]any{"visible": false})
	if err == nil || !strings.Contains(err.Error(), "Cannot observe job "+testID) || !strings.Contains(err.Error(), "Temporary failure") {
		t.Fatalf("unexpected error: %v", err)
	}
	if submissions.Load() != 1 {
		t.Fatalf("submitted %d times", submissions.Load())
	}
}

func TestTimeoutAndCancellationAttemptOnlyQueuedCleanup(t *testing.T) {
	for _, state := range []string{"cancelled", "running"} {
		for _, callerCancel := range []bool{false, true} {
			t.Run(state+map[bool]string{true: "/caller", false: "/timeout"}[callerCancel], func(t *testing.T) {
				var submissions, deletions atomic.Int32
				ctx, cancel := context.WithCancel(context.Background())
				defer cancel()
				c := testClient(t, func(w http.ResponseWriter, r *http.Request) {
					switch r.Method {
					case http.MethodPost:
						submissions.Add(1)
						writeJob(w, "queued")
					case http.MethodDelete:
						deletions.Add(1)
						writeJob(w, state)
					default:
						writeJob(w, "running")
						if callerCancel {
							cancel()
						}
					}
				})
				c.config.RequestTimeout = 10 * time.Millisecond
				_, err := c.Execute(ctx, "set_visibility", map[string]any{})
				if err == nil || !strings.Contains(err.Error(), testID) || !strings.Contains(err.Error(), "status="+state) {
					t.Fatalf("unexpected error: %v", err)
				}
				if callerCancel && !strings.Contains(err.Error(), "Caller cancelled") {
					t.Fatal(err)
				}
				if submissions.Load() != 1 || deletions.Load() != 1 {
					t.Fatalf("POST=%d DELETE=%d", submissions.Load(), deletions.Load())
				}
			})
		}
	}
}

func TestSubmitIsAsynchronousAndKeepsExtraFields(t *testing.T) {
	var calls atomic.Int32
	c := testClient(t, func(w http.ResponseWriter, r *http.Request) { calls.Add(1); writeJob(w, "queued") })
	job, err := c.Submit(context.Background(), "render_image", map[string]any{"path": "test.png"})
	if err != nil || job.Status() != "queued" || job["extension"] != float64(123) {
		t.Fatalf("job=%v err=%v", job, err)
	}
	if calls.Load() != 1 {
		t.Fatal("render submission must not poll")
	}
}

func TestRequestRejectsRedirectsAndLostSubmission(t *testing.T) {
	var received atomic.Int32
	target := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { received.Add(1) }))
	defer target.Close()
	c := testClient(t, func(w http.ResponseWriter, r *http.Request) { http.Redirect(w, r, target.URL, 307) })
	if _, err := c.Submit(context.Background(), "save_scene", map[string]any{}); err == nil {
		t.Fatal("expected redirect error")
	}
	if received.Load() != 0 {
		t.Fatal("credentials followed redirect")
	}
	c.http.Timeout = time.Millisecond
	c.config.BridgeURL = "http://127.0.0.1:1"
	_, err := c.Submit(context.Background(), "save_scene", map[string]any{})
	if err == nil || !strings.Contains(err.Error(), "unknown outcome") {
		t.Fatalf("unexpected error: %v", err)
	}
}

func TestInvalidAndFailedJobsRetainID(t *testing.T) {
	for _, body := range []string{
		`{"id":"` + testID + `","operation":"save_scene","status":"invalid"}`,
		`{"id":"` + testID + `","operation":"save_scene","status":"failed","error":"disk full"}`,
	} {
		c := testClient(t, func(w http.ResponseWriter, r *http.Request) { _, _ = w.Write([]byte(body)) })
		_, err := c.Execute(context.Background(), "save_scene", map[string]any{})
		if err == nil || !strings.Contains(err.Error(), testID) {
			t.Fatalf("lost ID: %v", err)
		}
	}
}

func TestSuccessfulJobReturnsResult(t *testing.T) {
	c := testClient(t, func(w http.ResponseWriter, r *http.Request) { writeJob(w, "succeeded") })
	value, err := c.Execute(context.Background(), "get_scene", map[string]any{})
	if err != nil || value.(map[string]any)["ok"] != true {
		t.Fatalf("value=%v err=%v", value, err)
	}
}

func TestAuthDiagnosis(t *testing.T) {
	client := testClient(t, func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, r.Header.Get("Authorization"), 401)
	})
	_, err := client.Health(context.Background())
	if err == nil || !strings.Contains(err.Error(), "401") || strings.Contains(err.Error(), client.config.Token) {
		t.Fatalf("expected safe authentication diagnosis: %v", err)
	}
}

func TestRetryConnectionAndPollingWithoutDuplicateSubmission(t *testing.T) {
	var submissions, polls, dials atomic.Int32
	c := testClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodPost {
			submissions.Add(1)
			writeJob(w, "queued")
			return
		}
		if polls.Add(1) == 1 {
			time.Sleep(80 * time.Millisecond)
		}
		writeJob(w, "succeeded")
	})
	transport := http.DefaultTransport.(*http.Transport).Clone()
	defer transport.CloseIdleConnections()
	dialer := &net.Dialer{}
	transport.DialContext = func(ctx context.Context, network, address string) (net.Conn, error) {
		if dials.Add(1) == 1 {
			return nil, context.DeadlineExceeded
		}
		return dialer.DialContext(ctx, network, address)
	}
	c.http.Transport = transport
	c.http.Timeout = 30 * time.Millisecond
	_, err := c.Execute(context.Background(), "set_visibility", map[string]any{})
	if err != nil || submissions.Load() != 1 || polls.Load() < 2 {
		t.Fatalf("err=%v POST=%d polls=%d", err, submissions.Load(), polls.Load())
	}
}

func TestLostPostResponseIsNotRetried(t *testing.T) {
	var submissions atomic.Int32
	c := testClient(t, func(w http.ResponseWriter, r *http.Request) {
		submissions.Add(1)
		time.Sleep(80 * time.Millisecond)
		writeJob(w, "queued")
	})
	c.http.Timeout = 30 * time.Millisecond
	_, err := c.Submit(context.Background(), "render_image", map[string]any{})
	if err == nil || submissions.Load() != 1 {
		t.Fatalf("err=%v POST=%d", err, submissions.Load())
	}
}
