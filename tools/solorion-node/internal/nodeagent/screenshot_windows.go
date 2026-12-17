//go:build windows

package nodeagent

import (
	"encoding/base64"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"

	"solorion.dev/solorion-node/internal/proto"
)

// Windows screenshot via PowerShell + System.Drawing. Works when the
// agent runs inside an interactive user session; a Session 0 service
// cannot see the desktop and CopyFromScreen will fail — that error is
// returned as-is rather than hidden.
func toolScreenshot() proto.ToolResult {
	tmp := filepath.Join(os.TempDir(), "solorion-screenshot.png")
	script := `
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
$bmp.Save('` + tmp + `', [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
Write-Output ($bounds.Width.ToString() + "x" + $bounds.Height.ToString())
`
	out, err := exec.Command("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script).CombinedOutput()
	if err != nil {
		return errResult("screenshot failed (agent must run in an interactive session): %v: %s", err, string(out))
	}
	data, err := os.ReadFile(tmp)
	if err != nil {
		return errResult("screenshot: read capture: %v", err)
	}
	_ = os.Remove(tmp)
	return proto.ToolResult{Content: []proto.ContentBlock{
		{Type: "text", Text: fmt.Sprintf("screenshot captured (%s, %d bytes PNG)", string(out), len(data))},
		{Type: "image", Data: base64.StdEncoding.EncodeToString(data), MimeType: "image/png"},
	}}
}
