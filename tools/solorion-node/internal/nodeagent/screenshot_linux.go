//go:build linux

package nodeagent

import (
	"encoding/base64"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"

	"solorion.dev/solorion-node/internal/proto"
)

// Linux screenshot: uses the first available capture tool when a desktop
// session exists (DISPLAY or WAYLAND_DISPLAY set). On a headless server
// there is no screen to capture, and the tool says so plainly instead
// of returning a fake or blank image.
func toolScreenshot() proto.ToolResult {
	display := os.Getenv("DISPLAY")
	wayland := os.Getenv("WAYLAND_DISPLAY")
	if display == "" && wayland == "" {
		return errResult("screenshot unavailable: no desktop session on this node (DISPLAY and WAYLAND_DISPLAY are unset — headless Linux server). The node service cannot capture a screen that does not exist; a per-session helper is Phase 3 work in the design.")
	}
	tmp := filepath.Join(os.TempDir(), "solorion-screenshot.png")
	attempts := [][]string{}
	if wayland != "" {
		attempts = append(attempts, []string{"grim", tmp})
	}
	attempts = append(attempts,
		[]string{"gnome-screenshot", "-f", tmp},
		[]string{"scrot", tmp},
		[]string{"import", "-window", "root", tmp},
	)
	var lastErr error
	for _, a := range attempts {
		if _, err := exec.LookPath(a[0]); err != nil {
			continue
		}
		if err := exec.Command(a[0], a[1:]...).Run(); err != nil {
			lastErr = err
			continue
		}
		data, err := os.ReadFile(tmp)
		if err != nil {
			lastErr = err
			continue
		}
		_ = os.Remove(tmp)
		return proto.ToolResult{Content: []proto.ContentBlock{
			{Type: "text", Text: fmt.Sprintf("screenshot captured via %s (%d bytes PNG)", a[0], len(data))},
			{Type: "image", Data: base64.StdEncoding.EncodeToString(data), MimeType: "image/png"},
		}}
	}
	return errResult("screenshot unavailable: desktop session present but no working capture tool found (tried grim, gnome-screenshot, scrot, import): %v", lastErr)
}
