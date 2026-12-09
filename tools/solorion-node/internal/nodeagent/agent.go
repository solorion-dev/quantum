// Package nodeagent is the Solorion node agent: enrollment client,
// identity store, and the dispatch connection loop that serves
// MCP-shaped tool calls from the hub.
package nodeagent

import (
	"bufio"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"time"

	"tailscale.com/tsnet"

	"solorion.dev/solorion-node/internal/proto"
)

// Version is the node agent version string.
const Version = "0.1.0-mvp"

// Capabilities advertised by this build.
func Capabilities() []string {
	return []string{"shell", "files", "screenshot", "system"}
}

// Identity is the node's persisted enrollment state.
type Identity struct {
	DeviceID      string `json:"device_id"`
	HubEnrollURL  string `json:"hub_enroll_url"`
	HubDispatch   string `json:"hub_dispatch"` // host:port for dispatch dial
	ClaimToken    string `json:"claim_token"`
	Hostname      string `json:"hostname"`
	EnrolledAt    string `json:"enrolled_at"`
	stateDir      string
	key           *ecdsa.PrivateKey
	cert          tls.Certificate
	caPool        *x509.CertPool
	caPEM         []byte
}

// StateDir returns the identity's state directory.
func (id *Identity) StateDir() string { return id.stateDir }

func stateFile(dir, name string) string { return filepath.Join(dir, name) }

// Enroll runs the enrollment flow: generate a keypair (kept on-device),
// POST a CSR + one-time code to the hub, then poll until the owner
// approves and the hub returns the signed certificate.
func Enroll(stateDir, hubEnrollURL, code string, pollTimeout time.Duration) (*Identity, error) {
	if err := os.MkdirAll(stateDir, 0o700); err != nil {
		return nil, err
	}
	keyPath := stateFile(stateDir, "key.pem")
	var key *ecdsa.PrivateKey
	if data, err := os.ReadFile(keyPath); err == nil {
		block, _ := pem.Decode(data)
		if block == nil {
			return nil, fmt.Errorf("bad key.pem")
		}
		key, err = x509.ParseECPrivateKey(block.Bytes)
		if err != nil {
			return nil, err
		}
	} else {
		key, err = ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
		if err != nil {
			return nil, err
		}
		der, err := x509.MarshalECPrivateKey(key)
		if err != nil {
			return nil, err
		}
		if err := os.WriteFile(keyPath, pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: der}), 0o600); err != nil {
			return nil, err
		}
	}
	hostname, _ := os.Hostname()
	csrDER, err := x509.CreateCertificateRequest(rand.Reader, &x509.CertificateRequest{
		Subject: pkix.Name{CommonName: "solorion-node-" + hostname, Organization: []string{"Solorion Node"}},
	}, key)
	if err != nil {
		return nil, err
	}
	csrPEM := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE REQUEST", Bytes: csrDER})

	// Bootstrap: the enrollment endpoint is authenticated by the one-time
	// code, so TLS verification is skipped for these two calls only; the
	// returned CA is pinned for everything afterwards. (Documented MVP
	// caveat — see README.)
	client := &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{InsecureSkipVerify: true}}} //nolint:gosec // enrollment bootstrap, code-authenticated
	reqBody, _ := json.Marshal(proto.EnrollRequest{
		Code:         code,
		Hostname:     hostname,
		OS:           runtime.GOOS,
		Arch:         runtime.GOARCH,
		Version:      Version,
		Capabilities: Capabilities(),
		CSRPEM:       string(csrPEM),
	})
	resp, err := client.Post(strings.TrimSuffix(hubEnrollURL, "/")+"/enroll", "application/json", strings.NewReader(string(reqBody)))
	if err != nil {
		return nil, fmt.Errorf("enroll POST: %w", err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("enroll refused (%s): %s", resp.Status, strings.TrimSpace(string(body)))
	}
	var er proto.EnrollResponse
	if err := json.Unmarshal(body, &er); err != nil {
		return nil, err
	}
	id := &Identity{
		DeviceID:     er.DeviceID,
		HubEnrollURL: hubEnrollURL,
		ClaimToken:   er.ClaimToken,
		Hostname:     hostname,
		EnrolledAt:   time.Now().UTC().Format(time.RFC3339),
		stateDir:     stateDir,
		key:          key,
		caPEM:        []byte(er.CAPEM),
	}
	if err := os.WriteFile(stateFile(stateDir, "ca.pem"), id.caPEM, 0o644); err != nil {
		return nil, err
	}
	if err := id.saveMeta(); err != nil {
		return nil, err
	}
	log.Printf("node: enrolled as %s, waiting for owner approval...", er.DeviceID)

	statusURL := fmt.Sprintf("%s/enroll/status?device_id=%s&claim=%s",
		strings.TrimSuffix(hubEnrollURL, "/"), er.DeviceID, er.ClaimToken)
	deadline := time.Now().Add(pollTimeout)
	for {
		resp, err := client.Get(statusURL)
		if err != nil {
			return nil, fmt.Errorf("status poll: %w", err)
		}
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			return nil, fmt.Errorf("status poll refused (%s): %s", resp.Status, strings.TrimSpace(string(body)))
		}
		var sr proto.EnrollStatusResponse
		if err := json.Unmarshal(body, &sr); err != nil {
			return nil, err
		}
		if sr.Status == "approved" && sr.CertPEM != "" {
			if err := os.WriteFile(stateFile(stateDir, "cert.pem"), []byte(sr.CertPEM), 0o644); err != nil {
				return nil, err
			}
			log.Printf("node: approved. Certificate saved for device %s", er.DeviceID)
			return Load(stateDir)
		}
		if time.Now().After(deadline) {
			return nil, fmt.Errorf("timed out waiting for owner approval (device %s still %s)", er.DeviceID, sr.Status)
		}
		time.Sleep(3 * time.Second)
	}
}

func (id *Identity) saveMeta() error {
	meta := struct {
		DeviceID     string `json:"device_id"`
		HubEnrollURL string `json:"hub_enroll_url"`
		HubDispatch  string `json:"hub_dispatch"`
		ClaimToken   string `json:"claim_token"`
		Hostname     string `json:"hostname"`
		EnrolledAt   string `json:"enrolled_at"`
	}{
		DeviceID: id.DeviceID, HubEnrollURL: id.HubEnrollURL, HubDispatch: id.HubDispatch,
		ClaimToken: id.ClaimToken, Hostname: id.Hostname, EnrolledAt: id.EnrolledAt,
	}
	data, err := json.MarshalIndent(meta, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(stateFile(id.stateDir, "device.json"), data, 0o600)
}

// SetDispatch records the hub dispatch address in the identity metadata.
func (id *Identity) SetDispatch(addr string) error {
	id.HubDispatch = addr
	return id.saveMeta()
}

// Load reads a previously enrolled identity from disk.
func Load(stateDir string) (*Identity, error) {
	data, err := os.ReadFile(stateFile(stateDir, "device.json"))
	if err != nil {
		return nil, fmt.Errorf("not enrolled (no device.json): %w", err)
	}
	var meta struct {
		DeviceID     string `json:"device_id"`
		HubEnrollURL string `json:"hub_enroll_url"`
		HubDispatch  string `json:"hub_dispatch"`
		ClaimToken   string `json:"claim_token"`
		Hostname     string `json:"hostname"`
		EnrolledAt   string `json:"enrolled_at"`
	}
	if err := json.Unmarshal(data, &meta); err != nil {
		return nil, err
	}
	cert, err := tls.LoadX509KeyPair(stateFile(stateDir, "cert.pem"), stateFile(stateDir, "key.pem"))
	if err != nil {
		return nil, fmt.Errorf("load keypair (enrollment incomplete?): %w", err)
	}
	caPEM, err := os.ReadFile(stateFile(stateDir, "ca.pem"))
	if err != nil {
		return nil, err
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(caPEM) {
		return nil, fmt.Errorf("bad ca.pem")
	}
	return &Identity{
		DeviceID: meta.DeviceID, HubEnrollURL: meta.HubEnrollURL, HubDispatch: meta.HubDispatch,
		ClaimToken: meta.ClaimToken, Hostname: meta.Hostname, EnrolledAt: meta.EnrolledAt,
		stateDir: stateDir, cert: cert, caPool: pool, caPEM: caPEM,
	}, nil
}

// Agent serves tool calls over the held dispatch connection.
type Agent struct {
	id        *Identity
	transport string // "tcp" or "tsnet"
	tsnetDir  string
}

// NewAgent builds an agent for an enrolled identity.
func NewAgent(id *Identity, transport string) *Agent {
	if transport == "" {
		transport = "tcp"
	}
	return &Agent{id: id, transport: transport, tsnetDir: filepath.Join(id.stateDir, "tsnet")}
}

// Run connects to the hub and serves until ctx is cancelled,
// reconnecting with backoff on failure.
func (a *Agent) Run(ctx context.Context) error {
	var ts *tsnet.Server
	if a.transport == "tsnet" {
		ts = &tsnet.Server{
			Hostname: "solorion-" + a.id.Hostname,
			Dir:      a.tsnetDir,
			AuthKey:  os.Getenv("TS_AUTHKEY"),
		}
		if err := ts.Start(); err != nil {
			return fmt.Errorf("tsnet start: %w", err)
		}
		defer ts.Close()
		log.Printf("node: tsnet up as %s (tailnet identity belongs to this program)", ts.Hostname)
	}
	backoff := 2 * time.Second
	for {
		if ctx.Err() != nil {
			return nil
		}
		err := a.serveOnce(ctx, ts)
		if err != nil && ctx.Err() == nil {
			log.Printf("node: dispatch connection ended: %v (reconnect in %s)", err, backoff)
			select {
			case <-time.After(backoff):
			case <-ctx.Done():
				return nil
			}
			if backoff < 30*time.Second {
				backoff *= 2
			}
			continue
		}
		return err
	}
}

func (a *Agent) dial(ctx context.Context, ts *tsnet.Server) (net.Conn, error) {
	addr := a.id.HubDispatch
	if addr == "" {
		return nil, fmt.Errorf("no hub dispatch address recorded; re-run enroll or pass --hub-dispatch")
	}
	tlsCfg := &tls.Config{
		Certificates: []tls.Certificate{a.id.cert},
		RootCAs:      a.id.caPool,
		ServerName:   "solorion-hub",
		MinVersion:   tls.VersionTLS13,
	}
	if ts != nil {
		raw, err := ts.Dial(ctx, "tcp", addr)
		if err != nil {
			return nil, err
		}
		conn := tls.Client(raw, tlsCfg)
		if err := conn.HandshakeContext(ctx); err != nil {
			raw.Close()
			return nil, err
		}
		return conn, nil
	}
	d := &tls.Dialer{Config: tlsCfg}
	return d.DialContext(ctx, "tcp", addr)
}

func (a *Agent) serveOnce(ctx context.Context, ts *tsnet.Server) error {
	conn, err := a.dial(ctx, ts)
	if err != nil {
		return err
	}
	defer conn.Close()
	go func() {
		<-ctx.Done()
		conn.Close()
	}()
	enc := json.NewEncoder(conn)
	var encMu sync.Mutex
	encode := func(v any) error {
		encMu.Lock()
		defer encMu.Unlock()
		return enc.Encode(v)
	}
	hello := proto.Hello{
		Type: "hello", DeviceID: a.id.DeviceID, Hostname: a.id.Hostname,
		OS: runtime.GOOS, Arch: runtime.GOARCH, Version: Version, Capabilities: Capabilities(),
	}
	if err := encode(hello); err != nil {
		return err
	}
	log.Printf("node: connected to hub dispatch at %s as %s", a.id.HubDispatch, a.id.DeviceID)

	// Heartbeat.
	stopPing := make(chan struct{})
	defer close(stopPing)
	go func() {
		t := time.NewTicker(30 * time.Second)
		defer t.Stop()
		for {
			select {
			case <-stopPing:
				return
			case <-t.C:
				_ = encode(proto.Ping{Type: "ping"})
			}
		}
	}()

	dec := json.NewDecoder(bufio.NewReader(conn))
	for {
		var req proto.RPCRequest
		if err := dec.Decode(&req); err != nil {
			return err
		}
		resp := a.dispatch(req)
		if err := encode(resp); err != nil {
			return err
		}
	}
}

func (a *Agent) dispatch(req proto.RPCRequest) proto.RPCResponse {
	switch req.Method {
	case "initialize":
		return ok(req.ID, map[string]any{
			"protocolVersion": "2024-11-05",
			"serverInfo":      map[string]string{"name": "solorion-node", "version": Version},
			"capabilities":    map[string]any{"tools": map[string]any{}},
		})
	case "tools/list":
		return ok(req.ID, proto.ToolsListResult{Tools: ToolDefs()})
	case "tools/call":
		var params proto.ToolCallParams
		if err := json.Unmarshal(req.Params, &params); err != nil {
			return fail(req.ID, -32602, "bad params: "+err.Error())
		}
		res := CallTool(params.Name, params.Arguments)
		raw, _ := json.Marshal(res)
		return proto.RPCResponse{JSONRPC: "2.0", ID: req.ID, Result: raw}
	default:
		return fail(req.ID, -32601, "method not found: "+req.Method)
	}
}

func ok(id int64, v any) proto.RPCResponse {
	raw, _ := json.Marshal(v)
	return proto.RPCResponse{JSONRPC: "2.0", ID: id, Result: raw}
}

func fail(id int64, code int, msg string) proto.RPCResponse {
	return proto.RPCResponse{JSONRPC: "2.0", ID: id, Error: &proto.RPCError{Code: code, Message: msg}}
}
