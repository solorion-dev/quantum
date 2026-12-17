// solorion-hub: the Solorion Node hub (MVP).
//
//	solorion-hub serve    --state DIR [--enroll :8801] [--dispatch :8802] [--admin 127.0.0.1:8803]
//	solorion-hub code     --admin http://127.0.0.1:8803
//	solorion-hub devices  --admin ...
//	solorion-hub approve  <device-id>
//	solorion-hub call     <device-id> <tool> '<json-args>'
package main

import (
	"bytes"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"

	"solorion.dev/solorion-node/internal/hub"
	"solorion.dev/solorion-node/internal/proto"
)

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "usage: solorion-hub <serve|code|devices|approve|call> [flags]")
		os.Exit(2)
	}
	switch os.Args[1] {
	case "serve":
		fs := flag.NewFlagSet("serve", flag.ExitOnError)
		state := fs.String("state", defaultHubState(), "hub state dir")
		enroll := fs.String("enroll", ":8801", "enrollment listen addr")
		dispatch := fs.String("dispatch", ":8802", "dispatch listen addr")
		admin := fs.String("admin", "127.0.0.1:8803", "admin listen addr (localhost)")
		_ = fs.Parse(os.Args[2:])
		h, err := hub.New(hub.Config{StateDir: *state, EnrollAddr: *enroll, DispatchAddr: *dispatch, AdminAddr: *admin})
		if err != nil {
			fatal(err)
		}
		if err := h.Serve(); err != nil {
			fatal(err)
		}
	case "code", "devices", "approve", "call":
		adminCmd(os.Args[1], os.Args[2:])
	default:
		fmt.Fprintln(os.Stderr, "unknown command:", os.Args[1])
		os.Exit(2)
	}
}

func defaultHubState() string {
	home, _ := os.UserHomeDir()
	return home + "/solorion-hub-state"
}

func adminCmd(cmd string, args []string) {
	fs := flag.NewFlagSet(cmd, flag.ExitOnError)
	admin := fs.String("admin", "http://127.0.0.1:8803", "hub admin API base URL")
	_ = fs.Parse(args)
	rest := fs.Args()
	base := *admin

	switch cmd {
	case "code":
		out := adminPost(base+"/codes", nil)
		fmt.Println(string(out["code"]))
	case "devices":
		resp, err := http.Get(base + "/devices")
		if err != nil {
			fatal(err)
		}
		defer resp.Body.Close()
		var devs []proto.Device
		if err := json.NewDecoder(resp.Body).Decode(&devs); err != nil {
			fatal(err)
		}
		for _, d := range devs {
			online := "offline"
			if d.Online {
				online = "online"
			}
			fmt.Printf("%s  %-22s %-8s %-10s %s  caps=%v last=%s\n", d.ID, d.Hostname, d.OS+"/"+d.Arch, d.Status, online, d.Capabilities, d.LastSeen)
		}
		if len(devs) == 0 {
			fmt.Println("(no devices)")
		}
	case "approve":
		if len(rest) < 1 {
			fmt.Fprintln(os.Stderr, "usage: solorion-hub approve <device-id>")
			os.Exit(2)
		}
		out := adminPost(base+"/approve", map[string]string{"device_id": rest[0]})
		fmt.Println("approved:", string(out["device_id"]))
	case "call":
		if len(rest) < 3 {
			fmt.Fprintln(os.Stderr, "usage: solorion-hub call <device-id> <tool> '<json-args>'")
			os.Exit(2)
		}
		out := adminPost(base+"/call", map[string]any{
			"agent":     "hub-cli",
			"device_id": rest[0],
			"tool":      rest[1],
			"arguments": json.RawMessage(rest[2]),
		})
		if e, ok := out["error"]; ok {
			fmt.Fprintln(os.Stderr, "call failed:", string(e))
			os.Exit(1)
		}
		pretty, _ := json.MarshalIndent(out["result"], "", "  ")
		fmt.Println(string(pretty))
	}
}

func adminPost(url string, body any) map[string]json.RawMessage {
	var rd io.Reader
	if body != nil {
		data, _ := json.Marshal(body)
		rd = bytes.NewReader(data)
	}
	resp, err := http.Post(url, "application/json", rd)
	if err != nil {
		fatal(err)
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(resp.Body)
	var out map[string]json.RawMessage
	if err := json.Unmarshal(data, &out); err != nil {
		fatal(fmt.Errorf("%s: %s", url, string(data)))
	}
	// Unquote simple string fields for convenient printing.
	simple := map[string]json.RawMessage{}
	for k, v := range out {
		var s string
		if err := json.Unmarshal(v, &s); err == nil {
			simple[k] = json.RawMessage(strconv(s))
		} else {
			simple[k] = v
		}
	}
	return simple
}

func strconv(s string) string { return s }

func fatal(err error) {
	fmt.Fprintln(os.Stderr, "error:", err)
	os.Exit(1)
}
