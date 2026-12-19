// Package bridge speaks the existing KeyShot Python bridge HTTP protocol.
package bridge

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/config"
)

// Job retains bridge extension fields such as timestamps and render metadata.
type Job map[string]any

func (j Job) ID() string     { value, _ := j["id"].(string); return value }
func (j Job) Status() string { value, _ := j["status"].(string); return value }

// JobError preserves the last known native task record for MCP error responses.
// A running record after a timeout does not imply the native operation failed.
type JobError struct {
	Message string
	Job     Job
	Cause   error
}

func (e *JobError) Error() string { return e.Message }
func (e *JobError) Unwrap() error { return e.Cause }

// A transport failure is evidence of lost contact, not proof of a crash.
type unreachableError struct{ message string }

func (e *unreachableError) Error() string { return e.message }

type Client struct {
	config       config.Config
	http         *http.Client
	pollInterval time.Duration
	retryDelay   time.Duration
	observations sync.Mutex
	lastHealth   map[string]any
	lastJob      map[string]any
}

const maxAttempts = 4

func New(cfg config.Config) *Client {
	return &Client{config: cfg, http: &http.Client{
		Timeout:       5 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}, pollInterval: 150 * time.Millisecond, retryDelay: 250 * time.Millisecond}
}

func (c *Client) request(ctx context.Context, path, method string, body any) (any, error) {
	for attempt := 0; ; attempt++ {
		value, retry, err := c.requestOnce(ctx, path, method, body)
		if err == nil || !retry || attempt+1 >= maxAttempts || ctx.Err() != nil {
			return value, err
		}
		timer := time.NewTimer(c.retryDelay * (1 << attempt))
		select {
		case <-ctx.Done():
			timer.Stop()
			return nil, err
		case <-timer.C:
		}
	}
}

func transientTransportError(err error) bool {
	var netErr net.Error
	return (errors.As(err, &netErr) && netErr.Timeout()) ||
		errors.Is(err, syscall.ECONNRESET) || errors.Is(err, syscall.ECONNREFUSED) ||
		errors.Is(err, syscall.EHOSTDOWN) || errors.Is(err, syscall.EHOSTUNREACH) ||
		errors.Is(err, syscall.ENETUNREACH) || errors.Is(err, io.EOF) ||
		errors.Is(err, io.ErrUnexpectedEOF)
}

func (c *Client) requestOnce(ctx context.Context, path, method string, body any) (any, bool, error) {
	var reader io.Reader
	if body != nil {
		encoded, err := json.Marshal(body)
		if err != nil {
			return nil, false, fmt.Errorf("encode bridge request: %w", err)
		}
		reader = bytes.NewReader(encoded)
	}
	var gotConnection atomic.Bool
	trace := &httptrace.ClientTrace{GotConn: func(httptrace.GotConnInfo) { gotConnection.Store(true) }}
	req, err := http.NewRequestWithContext(httptrace.WithClientTrace(ctx, trace), method, c.config.BridgeURL+path, reader)
	if err != nil {
		return nil, false, errors.New("invalid bridge request")
	}
	req.Header.Set("Authorization", "Bearer "+c.config.Token)
	req.Header.Set("Content-Type", "application/json")
	response, err := c.http.Do(req)
	if err != nil {
		if errors.Is(ctx.Err(), context.Canceled) {
			return nil, false, ctx.Err()
		}
		hint := "Check the bridge port and allowedClient."
		switch {
		case errors.Is(err, syscall.EHOSTDOWN), errors.Is(err, syscall.EHOSTUNREACH), errors.Is(err, syscall.ENETUNREACH):
			hint = "Host unreachable. Check the Windows machine, IP address, LAN and VPN route."
		case errors.Is(err, context.DeadlineExceeded), errors.Is(err, syscall.ETIMEDOUT):
			hint = "Timeout. KeyShot may be busy, hung, exited, or unreachable. Check the Windows crash report and network (keyshot.ps1 crash / diagnose)."
		case errors.Is(err, syscall.ECONNREFUSED):
			hint = "Connection refused. Start the script inside KeyShot and check idleSeconds."
		case errors.Is(err, syscall.ECONNRESET), errors.Is(err, io.EOF):
			hint = "Connection closed. Check source IP against allowedClient."
		}
		message := fmt.Sprintf("KeyShot bridge unavailable at %s. %s", c.config.BridgeURL, hint)
		if method == http.MethodPost {
			message += " A lost submission response has an unknown outcome; inspect the scene before retrying."
		}
		// Do not expose request headers, transport diagnostics, or authentication.
		// POST may be retried only before a connection was assigned.
		retry := transientTransportError(err) && (method != http.MethodPost || !gotConnection.Load())
		return nil, retry, &unreachableError{message: message}
	}
	defer response.Body.Close()
	if response.StatusCode == http.StatusUnauthorized {
		return nil, false, errors.New("HTTP 401: bridge token mismatch. Check client and KeyShot pairing")
	}
	var value any
	if err := json.NewDecoder(io.LimitReader(response.Body, 16<<20)).Decode(&value); err != nil {
		message := "Bridge returned invalid JSON"
		if method == http.MethodPost {
			message += "; submission outcome is unknown. Inspect the scene before retrying."
		}
		if transientTransportError(err) {
			return nil, method != http.MethodPost, &unreachableError{message: message}
		}
		return nil, false, errors.New(message)
	}
	if response.StatusCode < 200 || response.StatusCode > 299 {
		if object, ok := value.(map[string]any); ok {
			if message, ok := object["error"].(string); ok {
				return nil, false, errors.New(message)
			}
		}
		return nil, false, fmt.Errorf("Bridge HTTP %d", response.StatusCode)
	}
	return value, false, nil
}

func (c *Client) Health(ctx context.Context) (any, error) {
	value, err := c.request(ctx, "/health", http.MethodGet, nil)
	if health, ok := value.(map[string]any); err == nil && ok {
		observation := map[string]any{"observedAt": time.Now().UTC()}
		for _, key := range []string{"sessionId", "dispatchState", "timerTicks", "dispatchAgeSeconds", "activeJob", "stopReason", "stopping"} {
			if item, exists := health[key]; exists {
				observation[key] = item
			}
		}
		c.observations.Lock()
		c.lastHealth = observation
		c.observations.Unlock()
	}
	return value, err
}

func (c *Client) observeJob(job Job) {
	observation := map[string]any{"observedAt": time.Now().UTC()}
	for _, key := range []string{"id", "operation", "status", "startedAt", "finishedAt", "context", "errorType", "error", "diagnostics"} {
		if item, exists := job[key]; exists {
			observation[key] = item
		}
	}
	c.observations.Lock()
	c.lastJob = observation
	c.observations.Unlock()
}

// UnavailableEvidence returns only recorded observations. A remote host's files
// are never read as if they were on the controller; the operator can run crash
// diagnostics on the KeyShot machine without opening any additional port.
func (c *Client) UnavailableEvidence(err error) map[string]any {
	var unreachable *unreachableError
	if !errors.As(err, &unreachable) {
		return nil
	}
	evidence := map[string]any{"connectionState": "unreachable", "processState": "unknown",
		"hint": "On the KeyShot host, run keyshot.ps1 crash. Check the last job and output before re-submitting work."}
	c.observations.Lock()
	if c.lastHealth != nil {
		evidence["lastObservedHealth"] = c.lastHealth
	}
	if c.lastJob != nil {
		evidence["lastObservedJob"] = c.lastJob
	}
	c.observations.Unlock()
	parsed, parseErr := url.Parse(c.config.BridgeURL)
	if parseErr == nil && c.config.Path != "" && (parsed.Hostname() == "localhost" || net.ParseIP(parsed.Hostname()).IsLoopback()) {
		base := strings.TrimSuffix(c.config.Path, filepath.Ext(c.config.Path))
		for key, suffix := range map[string]string{"localHeartbeat": ".status.json", "localJobJournal": ".job.json", "previousInterruptedJob": ".interrupted.json"} {
			if record := readDiagnosticRecord(base + suffix); record != nil {
				evidence[key] = record
			}
		}
	}
	return evidence
}

func readDiagnosticRecord(path string) map[string]any {
	file, err := os.Open(path)
	if err != nil {
		return nil
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, (256<<10)+1))
	if err != nil || len(data) > 256<<10 {
		return nil
	}
	var record map[string]any
	if json.Unmarshal(data, &record) != nil {
		return nil
	}
	return record
}

func (c *Client) Stop(ctx context.Context) (any, error) {
	return c.request(ctx, "/shutdown", http.MethodPost, nil)
}

func parseJob(value any) (Job, error) {
	object, ok := value.(map[string]any)
	if !ok {
		return nil, errors.New("Bridge returned an invalid job")
	}
	job := Job(object)
	_, idOK := job["id"].(string)
	_, operationOK := job["operation"].(string)
	statusOK := false
	switch job.Status() {
	case "queued", "running", "succeeded", "failed", "cancelled":
		statusOK = true
	}
	errorOK := true
	if value, present := job["error"]; present {
		_, errorOK = value.(string)
	}
	if !idOK || !operationOK || !statusOK || !errorOK {
		if idOK {
			return nil, fmt.Errorf("Bridge returned an invalid job %s; use keyshot_get_job before resubmitting", job.ID())
		}
		return nil, errors.New("Bridge returned an invalid job; submission outcome may be unknown. Do not resubmit blindly")
	}
	return job, nil
}

func (c *Client) Submit(ctx context.Context, operation string, args map[string]any) (Job, error) {
	value, err := c.request(ctx, "/jobs", http.MethodPost, map[string]any{"operation": operation, "args": args})
	if err != nil {
		return nil, err
	}
	job, err := parseJob(value)
	if err == nil {
		c.observeJob(job)
	}
	return job, err
}

func (c *Client) jobRequest(ctx context.Context, id, method string) (Job, error) {
	value, err := c.request(ctx, "/jobs/"+url.PathEscape(id), method, nil)
	if err == nil {
		var job Job
		job, err = parseJob(value)
		if err == nil {
			if job.ID() != id {
				err = errors.New("bridge returned a different job ID")
			} else {
				c.observeJob(job)
				return job, nil
			}
		}
	}
	return nil, fmt.Errorf("job %s: %w", id, err)
}

func (c *Client) GetJob(ctx context.Context, id string) (Job, error) {
	return c.jobRequest(ctx, id, http.MethodGet)
}

func (c *Client) CancelJob(ctx context.Context, id string) (Job, error) {
	return c.jobRequest(ctx, id, http.MethodDelete)
}

// Execute submits exactly once. A timeout or caller cancellation only attempts
// to cancel queued work; the bridge never interrupts a native running operation.
func (c *Client) Execute(ctx context.Context, operation string, args map[string]any) (any, error) {
	submitted, err := c.Submit(ctx, operation, args)
	if err != nil {
		return nil, err
	}
	waitCtx, cancel := context.WithTimeout(ctx, c.config.RequestTimeout)
	defer cancel()
	lastJob := submitted
	for waitCtx.Err() == nil {
		job, err := c.GetJob(waitCtx, submitted.ID())
		if waitCtx.Err() != nil {
			break
		}
		if err != nil {
			return nil, &JobError{Message: fmt.Sprintf("Cannot observe job %s: %v. The job may still run; use keyshot_get_job to check it before resubmitting", submitted.ID(), err), Job: lastJob, Cause: err}
		}
		lastJob = job
		switch job.Status() {
		case "succeeded":
			result := job["result"]
			if diagnostics, ok := job["diagnostics"].(map[string]any); ok && len(diagnostics) > 0 {
				if object, ok := result.(map[string]any); ok {
					object["diagnostics"] = diagnostics
					object["jobId"] = job.ID()
				}
			}
			return result, nil
		case "failed", "cancelled":
			message, ok := job["error"].(string)
			if !ok {
				message = job.Status()
			}
			return nil, &JobError{Message: fmt.Sprintf("%s (job %s)", message, job.ID()), Job: job}
		}
		timer := time.NewTimer(c.pollInterval)
		select {
		case <-waitCtx.Done():
			timer.Stop()
		case <-timer.C:
		}
	}
	// A bounded fresh context permits queue cleanup even after MCP cancellation.
	cleanupCtx, cleanupCancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cleanupCancel()
	state := "unknown"
	cleanupJob, cleanupErr := c.CancelJob(cleanupCtx, submitted.ID())
	if cleanupErr == nil {
		state = cleanupJob.Status()
		lastJob = cleanupJob
	}
	reason := "Wait timed out"
	if ctx.Err() != nil {
		reason = "Caller cancelled wait"
	}
	return nil, &JobError{Message: fmt.Sprintf("%s for job %s; status=%s. Queued work is cancelled when possible. Running work may still finish. Use keyshot_get_job; do not resubmit blindly", reason, submitted.ID(), state), Job: lastJob, Cause: cleanupErr}
}
