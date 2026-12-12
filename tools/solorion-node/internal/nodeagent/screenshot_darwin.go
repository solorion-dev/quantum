//go:build darwin

package nodeagent

import "solorion.dev/solorion-node/internal/proto"

// macOS is gated in the design (Developer ID signing required for TCC
// grants to survive updates), so the MVP screenshot tool is an honest
// stub on this platform.
func toolScreenshot() proto.ToolResult {
	return errResult("screenshot unavailable: macOS support is gated on Developer ID signing (design section 9) and is not part of the MVP.")
}
