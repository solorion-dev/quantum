// Package hub implements the Solorion hub MVP: device registry with
// pending -> approved enrollment, one-time enrollment codes, an mTLS
// dispatch server that routes MCP-shaped tool calls to connected nodes,
// a localhost admin API, and an append-only JSONL audit log.
package hub

import (
	"bufio"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"solorion.dev/solorion-node/internal/hubca"
	"solorion.dev/solorion-node/internal/proto"
)

// Config holds hub listener addresses and state location.
type Config struct {
	StateDir     string
	EnrollAddr   string // HTTPS, one-time-code authenticated
	DispatchAddr string // mTLS, nodes hold this connection open
	AdminAddr    string // HTTP, localhost only
}

// deviceRecord is the persisted registry entry (superset of proto.Device).
type deviceRecord struct {
	proto.Device
	CSRPEM     string `json:"csr_pem"`
	ClaimHash  string `json:"claim_hash"`
	CertPEM    string `json:"cert_pem,omitempty"`
}

type codeRecord struct {
	Hash      string    `json:"hash"`
	ExpiresAt time.Time `json:"expires_at"`
	Used      bool      `json:"used"`
}

type registry struct {
	Devices map[string]*deviceRecord `json:"devices"`
	Codes   map[string]*codeRecord   `json:"codes"` // keyed by hash
}

// Hub is the running hub.
type Hub struct {
	cfg   Config
	ca    *hubca.CA
	mu    sync.Mutex
	reg   *registry
	conns map[string]*nodeConn // deviceID -> live dispatch conn
	audit *os.File
}

// nodeConn is one node's held dispatch connection.
type nodeConn struct {
	conn    net.Conn
	enc     *json.Encoder
	mu      sync.Mutex // serializes writes + pending map
	nextID  int64
	pending map[int64]chan proto.RPCResponse
}

func (nc *nodeConn) call(method string, params any) (proto.RPCResponse, error) {
	raw, err := json.Marshal(params)
	if err != nil {
		return proto.RPCResponse{}, err
	}
	nc.mu.Lock()
	nc.nextID++
	id := nc.nextID
	ch := make(chan proto.RPCResponse, 1)
	nc.pending[id] = ch
	err = nc.enc.Encode(proto.RPCRequest{JSONRPC: "2.0", ID: id, Method: method, Params: raw})
	nc.mu.Unlock()
	if err != nil {
		nc.mu.Lock()
		delete(nc.pending, id)
		nc.mu.Unlock()
		return proto.RPCResponse{}, err
	}
	select {
	case resp := <-ch:
		return resp, nil
	case <-time.After(120 * time.Second):
		nc.mu.Lock()
		delete(nc.pending, id)
		nc.mu.Unlock()
		return proto.RPCResponse{}, fmt.Errorf("dispatch timeout")
	}
}

// New loads (or initializes) hub state and the CA.
func New(cfg Config) (*Hub, error) {
	if err := os.MkdirAll(cfg.StateDir, 0o700); err != nil {
		return nil, err
	}
	ca, err := hubca.LoadOrCreate(cfg.StateDir)
	if err != nil {
		return nil, err
	}
	h := &Hub{cfg: cfg, ca: ca, conns: map[string]*nodeConn{}}
	regPath := filepath.Join(cfg.StateDir, "registry.json")
	if data, err := os.ReadFile(regPath); err == nil {
		if err := json.Unmarshal(data, &h.reg); err != nil {
			return nil, fmt.Errorf("registry: %w", err)
		}
	}
	if h.reg == nil {
		h.reg = &registry{Devices: map[string]*deviceRecord{}, Codes: map[string]*codeRecord{}}
	}
	if h.reg.Devices == nil {
		h.reg.Devices = map[string]*deviceRecord{}
	}
	if h.reg.Codes == nil {
		h.reg.Codes = map[string]*codeRecord{}
	}
	af, err := os.OpenFile(filepath.Join(cfg.StateDir, "audit.jsonl"), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		return nil, err
	}
	h.audit = af
	return h, nil
}

func (h *Hub) save() {
	data, err := json.MarshalIndent(h.reg, "", "  ")
	if err != nil {
		log.Printf("hub: registry marshal: %v", err)
		return
	}
	tmp := filepath.Join(h.cfg.StateDir, "registry.json.tmp")
	if err := os.WriteFile(tmp, data, 0o600); err != nil {
		log.Printf("hub: registry write: %v", err)
		return
	}
	_ = os.Rename(tmp, filepath.Join(h.cfg.StateDir, "registry.json"))
}

func hashOf(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

const codeAlphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

// NewCode mints a one-time enrollment code (10 minutes TTL).
func (h *Hub) NewCode() (string, error) {
	b := make([]byte, 10)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	var sb strings.Builder
	for i, c := range b {
		if i == 5 {
			sb.WriteByte('-')
		}
		sb.WriteByte(codeAlphabet[int(c)%len(codeAlphabet)])
	}
	code := sb.String()
	h.mu.Lock()
	h.reg.Codes[hashOf(code)] = &codeRecord{Hash: hashOf(code), ExpiresAt: time.Now().Add(10 * time.Minute)}
	h.save()
	h.mu.Unlock()
	return code, nil
}

// Devices returns the registry snapshot for the admin API / CLI.
func (h *Hub) Devices() []proto.Device {
	h.mu.Lock()
	defer h.mu.Unlock()
	out := make([]proto.Device, 0, len(h.reg.Devices))
	for _, d := range h.reg.Devices {
		dev := d.Device
		_, dev.Online = h.conns[dev.ID]
		out = append(out, dev)
	}
	return out
}

// Approve marks a pending device approved and signs its certificate.
func (h *Hub) Approve(deviceID string) error {
	h.mu.Lock()
	defer h.mu.Unlock()
	d, ok := h.reg.Devices[deviceID]
	if !ok {
		return fmt.Errorf("unknown device %s", deviceID)
	}
	if d.Status == "approved" {
		return nil
	}
	certPEM, err := h.ca.SignCSR([]byte(d.CSRPEM), deviceID)
	if err != nil {
		return err
	}
	d.CertPEM = string(certPEM)
	d.Status = "approved"
	d.ApprovedAt = time.Now().UTC().Format(time.RFC3339)
	h.save()
	return nil
}

// AuditEntry is one audit log line.
type AuditEntry struct {
	TS         string `json:"ts"`
	Agent      string `json:"agent"`
	DeviceID   string `json:"device_id"`
	Tool       string `json:"tool"`
	Args       string `json:"args_summary"`
	OK         bool   `json:"ok"`
	Error      string `json:"error,omitempty"`
	DurationMS int64  `json:"duration_ms"`
}

func (h *Hub) writeAudit(e AuditEntry) {
	line, err := json.Marshal(e)
	if err != nil {
		return
	}
	h.mu.Lock()
	_, _ = h.audit.Write(append(line, '\n'))
	h.mu.Unlock()
}

// toolCapability maps an MCP tool name to the capability it needs.
func toolCapability(tool string) string {
	switch {
	case strings.HasPrefix(tool, "shell_"):
		return "shell"
	case strings.HasPrefix(tool, "file_"):
		return "files"
	case tool == "screenshot":
		return "screenshot"
	default:
		return ""
	}
}

// Call dispatches one tool call to a connected, approved node and audits it.
func (h *Hub) Call(agent, deviceID, tool string, args json.RawMessage) (json.RawMessage, error) {
	start := time.Now()
	entry := AuditEntry{TS: start.UTC().Format(time.RFC3339), Agent: agent, DeviceID: deviceID, Tool: tool}
	if len(args) > 0 {
		s := string(args)
		if len(s) > 300 {
			s = s[:300] + "..."
		}
		entry.Args = s
	}
	finish := func(res json.RawMessage, err error) (json.RawMessage, error) {
		entry.DurationMS = time.Since(start).Milliseconds()
		entry.OK = err == nil
		if err != nil {
			entry.Error = err.Error()
		}
		h.writeAudit(entry)
		return res, err
	}

	h.mu.Lock()
	d, ok := h.reg.Devices[deviceID]
	nc, online := h.conns[deviceID]
	h.mu.Unlock()
	if !ok {
		return finish(nil, fmt.Errorf("unknown device %s", deviceID))
	}
	if d.Status != "approved" {
		return finish(nil, fmt.Errorf("device %s is not approved (status %s)", deviceID, d.Status))
	}
	if cap := toolCapability(tool); cap != "" {
		granted := false
		for _, c := range d.Capabilities {
			if c == cap {
				granted = true
			}
		}
		if !granted {
			return finish(nil, fmt.Errorf("device %s does not advertise capability %q", deviceID, cap))
		}
	}
	if !online {
		return finish(nil, fmt.Errorf("device %s is offline", deviceID))
	}
	resp, err := nc.call("tools/call", proto.ToolCallParams{Name: tool, Arguments: args})
	if err != nil {
		return finish(nil, err)
	}
	if resp.Error != nil {
		return finish(nil, fmt.Errorf("node error %d: %s", resp.Error.Code, resp.Error.Message))
	}
	return finish(resp.Result, nil)
}

// ---- enrollment server ----

func (h *Hub) handleEnroll(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "POST only", http.StatusMethodNotAllowed)
		return
	}
	var req proto.EnrollRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, "bad json", http.StatusBadRequest)
		return
	}
	deviceID, err := hubca.FingerprintCSR([]byte(req.CSRPEM))
	if err != nil {
		http.Error(w, "bad csr: "+err.Error(), http.StatusBadRequest)
		return
	}
	claim := make([]byte, 24)
	if _, err := rand.Read(claim); err != nil {
		http.Error(w, "rng", http.StatusInternalServerError)
		return
	}
	claimTok := hex.EncodeToString(claim)

	h.mu.Lock()
	defer h.mu.Unlock()
	if existing, ok := h.reg.Devices[deviceID]; ok {
		// Re-enrollment of the same keypair: return its current state.
		resp := proto.EnrollResponse{DeviceID: deviceID, Status: existing.Status, ClaimToken: claimTok, CAPEM: string(h.ca.CertPEM)}
		existing.ClaimHash = hashOf(claimTok)
		h.save()
		writeJSON(w, resp)
		return
	}
	rec, ok := h.reg.Codes[hashOf(req.Code)]
	if !ok || rec.Used || time.Now().After(rec.ExpiresAt) {
		http.Error(w, "invalid, used, or expired enrollment code", http.StatusForbidden)
		return
	}
	rec.Used = true
	d := &deviceRecord{
		Device: proto.Device{
			ID:           deviceID,
			Hostname:     req.Hostname,
			OS:           req.OS,
			Arch:         req.Arch,
			Version:      req.Version,
			Capabilities: req.Capabilities,
			Status:       "pending",
			Fingerprint:  deviceID,
			EnrolledAt:   time.Now().UTC().Format(time.RFC3339),
		},
		CSRPEM:    req.CSRPEM,
		ClaimHash: hashOf(claimTok),
	}
	h.reg.Devices[deviceID] = d
	h.save()
	writeJSON(w, proto.EnrollResponse{DeviceID: deviceID, Status: "pending", ClaimToken: claimTok, CAPEM: string(h.ca.CertPEM)})
}

func (h *Hub) handleEnrollStatus(w http.ResponseWriter, r *http.Request) {
	deviceID := r.URL.Query().Get("device_id")
	claim := r.URL.Query().Get("claim")
	h.mu.Lock()
	defer h.mu.Unlock()
	d, ok := h.reg.Devices[deviceID]
	if !ok || claim == "" || hashOf(claim) != d.ClaimHash {
		http.Error(w, "unknown device or bad claim token", http.StatusForbidden)
		return
	}
	resp := proto.EnrollStatusResponse{DeviceID: deviceID, Status: d.Status}
	if d.Status == "approved" {
		resp.CertPEM = d.CertPEM
	}
	writeJSON(w, resp)
}

func writeJSON(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(v)
}

// ---- dispatch server ----

func (h *Hub) serveDispatch(ln net.Listener) {
	for {
		conn, err := ln.Accept()
		if err != nil {
			log.Printf("hub: dispatch accept: %v", err)
			return
		}
		go h.handleNodeConn(conn)
	}
}

func (h *Hub) handleNodeConn(conn net.Conn) {
	defer conn.Close()
	tlsConn, ok := conn.(*tls.Conn)
	if !ok {
		return
	}
	if err := tlsConn.Handshake(); err != nil {
		log.Printf("hub: dispatch handshake: %v", err)
		return
	}
	state := tlsConn.ConnectionState()
	if len(state.PeerCertificates) == 0 {
		return
	}
	deviceID := state.PeerCertificates[0].Subject.CommonName

	h.mu.Lock()
	d, known := h.reg.Devices[deviceID]
	if !known || d.Status != "approved" {
		h.mu.Unlock()
		log.Printf("hub: dispatch rejected device %q (known=%v)", deviceID, known)
		return
	}
	nc := &nodeConn{conn: conn, enc: json.NewEncoder(conn), pending: map[int64]chan proto.RPCResponse{}}
	if old, exists := h.conns[deviceID]; exists {
		_ = old.conn.Close()
	}
	h.conns[deviceID] = nc
	d.LastSeen = time.Now().UTC().Format(time.RFC3339)
	h.save()
	h.mu.Unlock()
	log.Printf("hub: node connected: %s (%s)", deviceID, d.Hostname)
	defer func() {
		h.mu.Lock()
		if h.conns[deviceID] == nc {
			delete(h.conns, deviceID)
		}
		h.mu.Unlock()
		log.Printf("hub: node disconnected: %s", deviceID)
	}()

	dec := json.NewDecoder(bufio.NewReader(conn))
	for {
		var raw json.RawMessage
		if err := dec.Decode(&raw); err != nil {
			return
		}
		var probe struct {
			Type string `json:"type"`
			ID   *int64 `json:"id"`
		}
		_ = json.Unmarshal(raw, &probe)
		switch {
		case probe.Type == "ping":
			h.mu.Lock()
			if dd, ok := h.reg.Devices[deviceID]; ok {
				dd.LastSeen = time.Now().UTC().Format(time.RFC3339)
			}
			h.mu.Unlock()
		case probe.Type == "hello":
			log.Printf("hub: hello from %s", deviceID)
		case probe.ID != nil:
			var resp proto.RPCResponse
			if err := json.Unmarshal(raw, &resp); err == nil {
				nc.mu.Lock()
				ch, ok := nc.pending[resp.ID]
				if ok {
					delete(nc.pending, resp.ID)
				}
				nc.mu.Unlock()
				if ok {
					ch <- resp
				}
			}
		}
	}
}

// ---- admin API (localhost) ----

func (h *Hub) adminMux() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/devices", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, h.Devices())
	})
	mux.HandleFunc("/codes", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.Error(w, "POST only", http.StatusMethodNotAllowed)
			return
		}
		code, err := h.NewCode()
		if err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		writeJSON(w, map[string]string{"code": code})
	})
	mux.HandleFunc("/approve", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.Error(w, "POST only", http.StatusMethodNotAllowed)
			return
		}
		var body struct {
			DeviceID string `json:"device_id"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			http.Error(w, "bad json", http.StatusBadRequest)
			return
		}
		if err := h.Approve(body.DeviceID); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		writeJSON(w, map[string]string{"status": "approved", "device_id": body.DeviceID})
	})
	mux.HandleFunc("/call", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.Error(w, "POST only", http.StatusMethodNotAllowed)
			return
		}
		var body struct {
			Agent     string          `json:"agent"`
			DeviceID  string          `json:"device_id"`
			Tool      string          `json:"tool"`
			Arguments json.RawMessage `json:"arguments"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			http.Error(w, "bad json", http.StatusBadRequest)
			return
		}
		if body.Agent == "" {
			body.Agent = "hub-cli"
		}
		res, err := h.Call(body.Agent, body.DeviceID, body.Tool, body.Arguments)
		if err != nil {
			writeJSON(w, map[string]string{"error": err.Error()})
			return
		}
		writeJSON(w, map[string]json.RawMessage{"result": res})
	})
	return mux
}

// Serve starts all three listeners and blocks.
func (h *Hub) Serve() error {
	// Enrollment: HTTPS with a CA-signed server cert. Nodes bootstrap with
	// the one-time code as the shared secret (see README caveat).
	srvCert, err := h.ca.ServerCert(
		[]string{"localhost", "tritium-linux", "tritium-linux.fairy-chinstrap.ts.net", "solorion-hub"},
		[]net.IP{net.ParseIP("127.0.0.1"), net.ParseIP("100.66.182.7"), net.ParseIP("192.168.4.196")},
	)
	if err != nil {
		return err
	}
	enrollMux := http.NewServeMux()
	enrollMux.HandleFunc("/enroll", h.handleEnroll)
	enrollMux.HandleFunc("/enroll/status", h.handleEnrollStatus)
	enrollSrv := &http.Server{
		Addr:      h.cfg.EnrollAddr,
		Handler:   enrollMux,
		TLSConfig: &tls.Config{Certificates: []tls.Certificate{srvCert}},
	}

	// Dispatch: mTLS, client certs verified against the hub CA.
	dispLn, err := tls.Listen("tcp", h.cfg.DispatchAddr, &tls.Config{
		Certificates: []tls.Certificate{srvCert},
		ClientAuth:   tls.RequireAndVerifyClientCert,
		ClientCAs:    h.ca.Pool(),
	})
	if err != nil {
		return err
	}
	go h.serveDispatch(dispLn)

	adminSrv := &http.Server{Addr: h.cfg.AdminAddr, Handler: h.adminMux()}
	go func() {
		log.Printf("hub: admin API on http://%s", h.cfg.AdminAddr)
		if err := adminSrv.ListenAndServe(); err != nil {
			log.Printf("hub: admin: %v", err)
		}
	}()

	log.Printf("hub: enrollment on https://%s, dispatch (mTLS) on %s", h.cfg.EnrollAddr, h.cfg.DispatchAddr)
	return enrollSrv.ListenAndServeTLS("", "")
}
