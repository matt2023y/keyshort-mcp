// Package server exposes the same tool contract as the JavaScript server.
package server

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"unicode/utf16"

	"github.com/google/jsonschema-go/jsonschema"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/keyshort-mcp/keyshort-mcp/go-server/internal/bridge"
)

const Version = "0.2.0"

// toolJSON is the JS server's tools/list contract, captured with its official
// MCP client. Keep descriptions, annotations and published schemas in sync.
//
//go:embed tools.json
var toolJSON []byte

type definition struct {
	Name        string               `json:"name"`
	Description string               `json:"description"`
	InputSchema map[string]any       `json:"inputSchema"`
	Annotations *mcp.ToolAnnotations `json:"annotations"`
	validator   *jsonschema.Resolved
}

func definitions() ([]definition, error) {
	var defs []definition
	if err := json.Unmarshal(toolJSON, &defs); err != nil {
		return nil, err
	}
	for i := range defs {
		// jsonschema-go validates draft 2020-12. Retain draft-07 in tools/list,
		// translating tuple syntax only for the internal validation schema.
		encoded, err := json.Marshal(modernSchema(defs[i].InputSchema))
		if err != nil {
			return nil, err
		}
		var schema jsonschema.Schema
		if err := json.Unmarshal(encoded, &schema); err != nil {
			return nil, err
		}
		defs[i].validator, err = schema.Resolve(&jsonschema.ResolveOptions{ValidateDefaults: true})
		if err != nil {
			return nil, fmt.Errorf("tool %s: %w", defs[i].Name, err)
		}
	}
	return defs, nil
}

func modernSchema(value any) any {
	switch value := value.(type) {
	case map[string]any:
		result := make(map[string]any, len(value))
		for key, child := range value {
			if key == "$schema" {
				result[key] = "https://json-schema.org/draft/2020-12/schema"
				continue
			}
			if key == "additionalItems" {
				continue
			}
			if key == "items" {
				if _, tuple := child.([]any); tuple {
					result["prefixItems"] = modernSchema(child)
					result["items"] = false
					continue
				}
			}
			result[key] = modernSchema(child)
		}
		return result
	case []any:
		result := make([]any, len(value))
		for i, child := range value {
			result[i] = modernSchema(child)
		}
		return result
	default:
		return value
	}
}

// jsWhitespace matches ECMAScript String.trim(), used by the existing Zod names.
func jsWhitespace(r rune) bool {
	switch r {
	case '\t', '\n', '\v', '\f', '\r', ' ', '\u00a0', '\u1680', '\u2028', '\u2029', '\u202f', '\u205f', '\u3000', '\ufeff':
		return true
	}
	return r >= '\u2000' && r <= '\u200a'
}

func (d definition) validate(raw json.RawMessage) (map[string]any, error) {
	args := map[string]any{}
	if len(raw) != 0 {
		if err := json.Unmarshal(raw, &args); err != nil || args == nil {
			return nil, errors.New("arguments must be a JSON object")
		}
	}
	// Zod transforms these names before checking length; file paths and filter
	// are deliberately left exactly as received.
	for _, key := range []string{"name", "material"} {
		if value, ok := args[key].(string); ok {
			args[key] = strings.TrimFunc(value, jsWhitespace)
		}
	}
	if err := d.validator.ApplyDefaults(&args); err != nil {
		return nil, err
	}
	// JSON Schema counts Unicode code points, whereas JS/Zod string limits use
	// UTF-16 code units. Apply the stricter original limits for astral characters.
	properties, _ := d.InputSchema["properties"].(map[string]any)
	for key, value := range args {
		text, ok := value.(string)
		if !ok {
			continue
		}
		property, _ := properties[key].(map[string]any)
		if maximum, ok := property["maxLength"].(float64); ok && len(utf16.Encode([]rune(text))) > int(maximum) {
			return nil, fmt.Errorf("%s exceeds its maximum string length", key)
		}
	}
	if err := d.validator.Validate(args); err != nil {
		return nil, err
	}
	return args, nil
}

func textResult(value any, isError bool) (*mcp.CallToolResult, error) {
	encoded, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		return nil, err
	}
	return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{Text: string(encoded)}}, IsError: isError}, nil
}

func New(client *bridge.Client) (*mcp.Server, error) {
	defs, err := definitions()
	if err != nil {
		return nil, err
	}
	server := mcp.NewServer(&mcp.Implementation{Name: "keyshort-mcp-go", Version: Version}, &mcp.ServerOptions{Capabilities: &mcp.ServerCapabilities{}})
	for _, def := range defs {
		server.AddTool(&mcp.Tool{Name: def.Name, Description: def.Description, InputSchema: def.InputSchema, Annotations: def.Annotations}, func(ctx context.Context, req *mcp.CallToolRequest) (*mcp.CallToolResult, error) {
			args, err := def.validate(req.Params.Arguments)
			if err != nil {
				return textResult(map[string]any{"error": "Invalid arguments: " + err.Error()}, true)
			}
			var result any
			switch def.Name {
			case "keyshot_status":
				result, err = client.Health(ctx)
			case "keyshot_get_job":
				result, err = client.GetJob(ctx, args["jobId"].(string))
			case "keyshot_cancel_job":
				result, err = client.CancelJob(ctx, args["jobId"].(string))
			case "keyshot_render_image":
				result, err = client.Submit(ctx, "render_image", args)
			default:
				result, err = client.Execute(ctx, strings.TrimPrefix(def.Name, "keyshot_"), args)
			}
			if err != nil {
				failure := map[string]any{"error": err.Error()}
				var jobError *bridge.JobError
				if errors.As(err, &jobError) {
					failure["job"] = jobError.Job
				}
				if evidence := client.UnavailableEvidence(err); evidence != nil {
					failure["diagnostics"] = evidence
				}
				return textResult(failure, true)
			}
			return textResult(result, false)
		})
	}
	return server, nil
}
