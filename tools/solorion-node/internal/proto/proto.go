// Package proto defines the wire types shared by the Solorion hub and node.
//
// The dispatch channel carries JSON-RPC 2.0 messages shaped like MCP
// (initialize / tools/list / tools/call with {content:[...]} results),
// one JSON object per line over an mTLS connection held open by the node.
package proto

import "encoding/json"

// RPCRequest is a JSON-RPC 2.0 request from hub to node.
type RPCRequest struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      int64           `json:"id"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params,omitempty"`
}

// RPCResponse is a JSON-RPC 2.0 response from node to hub.
type RPCResponse struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      int64           `json:"id"`
	Result  json.RawMessage `json:"result,omitempty"`
	Error   *RPCError       `json:"error,omitempty"`
}

// RPCError is a JSON-RPC 2.0 error object.
type RPCError struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
}

// Hello is the first message a node sends on the dispatch connection.
type Hello struct {
	Type         string   `json:"type"` // always "hello"
	DeviceID     string   `json:"device_id"`
	Hostname     string   `json:"hostname"`
	OS           string   `json:"os"`
	Arch         string   `json:"arch"`
	Version      string   `json:"version"`
	Capabilities []string `json:"capabilities"`
}

// Ping is a node heartbeat on the dispatch connection.
type Ping struct {
	Type string `json:"type"` // always "ping"
}

// ToolCallParams mirrors MCP tools/call params.
type ToolCallParams struct {
	Name      string          `json:"name"`
	Arguments json.RawMessage `json:"arguments,omitempty"`
}

// ToolResult mirrors MCP tools/call result content.
type ToolResult struct {
	Content []ContentBlock `json:"content"`
	IsError bool           `json:"isError,omitempty"`
}

// ContentBlock is one MCP content block (text or image).
type ContentBlock struct {
	Type     string `json:"type"` // "text" or "image"
	Text     string `json:"text,omitempty"`
	Data     string `json:"data,omitempty"` // base64, for image
	MimeType string `json:"mimeType,omitempty"`
}

// ToolDef describes one tool in tools/list output.
type ToolDef struct {
	Name        string          `json:"name"`
	Description string          `json:"description"`
	InputSchema json.RawMessage `json:"inputSchema"`
}

// ToolsListResult mirrors MCP tools/list result.
type ToolsListResult struct {
	Tools []ToolDef `json:"tools"`
}

// EnrollRequest is POSTed by a node to the hub enrollment endpoint.
type EnrollRequest struct {
	Code         string   `json:"code"`
	Hostname     string   `json:"hostname"`
	OS           string   `json:"os"`
	Arch         string   `json:"arch"`
	Version      string   `json:"version"`
	Capabilities []string `json:"capabilities"`
	CSRPEM       string   `json:"csr_pem"`
}

// EnrollResponse is returned by the hub enrollment endpoint.
type EnrollResponse struct {
	DeviceID   string `json:"device_id"`
	Status     string `json:"status"` // "pending"
	ClaimToken string `json:"claim_token"`
	CAPEM      string `json:"ca_pem"`
}

// EnrollStatusResponse is returned by the enrollment status poll.
type EnrollStatusResponse struct {
	DeviceID string `json:"device_id"`
	Status   string `json:"status"` // "pending" | "approved"
	CertPEM  string `json:"cert_pem,omitempty"`
}

// Device is one registry record on the hub.
type Device struct {
	ID           string   `json:"id"`
	Hostname     string   `json:"hostname"`
	OS           string   `json:"os"`
	Arch         string   `json:"arch"`
	Version      string   `json:"version"`
	Capabilities []string `json:"capabilities"`
	Status       string   `json:"status"` // "pending" | "approved"
	Fingerprint  string   `json:"fingerprint"`
	EnrolledAt   string   `json:"enrolled_at"`
	ApprovedAt   string   `json:"approved_at,omitempty"`
	LastSeen     string   `json:"last_seen,omitempty"`
	Online       bool     `json:"online"`
}
