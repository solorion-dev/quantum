package nodeagent

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"runtime"
	"strings"
	"time"

	"solorion.dev/solorion-node/internal/proto"
)

// ToolDefs returns the MCP tool definitions this node serves.
func ToolDefs() []proto.ToolDef {
	schema := func(s string) json.RawMessage { return json.RawMessage(s) }
	return []proto.ToolDef{
		{
			Name:        "shell_exec",
			Description: "Run a shell command on the node (sh -c on Unix, PowerShell on Windows) and return stdout, stderr and exit code.",
			InputSchema: schema(`{"type":"object","properties":{"command":{"type":"string"},"timeout_sec":{"type":"number"}},"required":["command"]}`),
		},
		{
			Name:        "file_read",
			Description: "Read a file on the node (max 1 MiB). Returns text, or base64 when the content is not valid UTF-8.",
			InputSchema: schema(`{"type":"object","properties":{"path":{"type":"string"}},"required":["path"]}`),
		},
		{
			Name:        "file_list",
			Description: "List a directory on the node.",
			InputSchema: schema(`{"type":"object","properties":{"path":{"type":"string"}},"required":["path"]}`),
		},
		{
			Name:        "file_write",
			Description: "Write (create or overwrite) a file on the node.",
			InputSchema: schema(`{"type":"object","properties":{"path":{"type":"string"},"content":{"type":"string"}},"required":["path","content"]}`),
		},
		{
			Name:        "screenshot",
			Description: "Capture the node's primary screen as a PNG. Requires an interactive desktop session; returns a clear error on headless nodes.",
			InputSchema: schema(`{"type":"object","properties":{}}`),
		},
		{
			Name:        "system_info",
			Description: "Hostname, OS, architecture and agent version of the node.",
			InputSchema: schema(`{"type":"object","properties":{}}`),
		},
	}
}

func textResult(s string) proto.ToolResult {
	return proto.ToolResult{Content: []proto.ContentBlock{{Type: "text", Text: s}}}
}

func errResult(format string, args ...any) proto.ToolResult {
	return proto.ToolResult{Content: []proto.ContentBlock{{Type: "text", Text: fmt.Sprintf(format, args...)}}, IsError: true}
}

// CallTool executes one tool by name with JSON arguments.
func CallTool(name string, rawArgs json.RawMessage) proto.ToolResult {
	args := map[string]any{}
	if len(rawArgs) > 0 {
		_ = json.Unmarshal(rawArgs, &args)
	}
	str := func(k string) string {
		if v, ok := args[k].(string); ok {
			return v
		}
		return ""
	}
	switch name {
	case "shell_exec":
		return toolShell(str("command"), args)
	case "file_read":
		return toolFileRead(str("path"))
	case "file_list":
		return toolFileList(str("path"))
	case "file_write":
		return toolFileWrite(str("path"), str("content"))
	case "screenshot":
		return toolScreenshot()
	case "system_info":
		host, _ := os.Hostname()
		return textResult(fmt.Sprintf("hostname=%s os=%s arch=%s agent=%s", host, runtime.GOOS, runtime.GOARCH, Version))
	default:
		return errResult("unknown tool: %s", name)
	}
}

func toolShell(command string, args map[string]any) proto.ToolResult {
	if strings.TrimSpace(command) == "" {
		return errResult("shell_exec: empty command")
	}
	timeout := 60 * time.Second
	if v, ok := args["timeout_sec"].(float64); ok && v > 0 {
		timeout = time.Duration(v) * time.Second
	}
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	var cmd *exec.Cmd
	if runtime.GOOS == "windows" {
		cmd = exec.CommandContext(ctx, "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command)
	} else {
		cmd = exec.CommandContext(ctx, "/bin/sh", "-c", command)
	}
	var stdout, stderr bytes.Buffer
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr
	err := cmd.Run()
	exit := 0
	if err != nil {
		if ee, ok := err.(*exec.ExitError); ok {
			exit = ee.ExitCode()
		} else {
			return errResult("shell_exec failed to run: %v", err)
		}
	}
	out := stdout.String()
	if len(out) > 64*1024 {
		out = out[:64*1024] + "\n[truncated]"
	}
	errOut := stderr.String()
	if len(errOut) > 16*1024 {
		errOut = errOut[:16*1024] + "\n[truncated]"
	}
	return textResult(fmt.Sprintf("exit_code=%d\nstdout:\n%s\nstderr:\n%s", exit, out, errOut))
}

func toolFileRead(path string) proto.ToolResult {
	if path == "" {
		return errResult("file_read: empty path")
	}
	info, err := os.Stat(path)
	if err != nil {
		return errResult("file_read: %v", err)
	}
	if info.IsDir() {
		return errResult("file_read: %s is a directory", path)
	}
	if info.Size() > 1<<20 {
		return errResult("file_read: %s is %d bytes, over the 1 MiB limit", path, info.Size())
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return errResult("file_read: %v", err)
	}
	if isText(data) {
		return textResult(string(data))
	}
	return textResult("base64:" + base64.StdEncoding.EncodeToString(data))
}

func isText(b []byte) bool {
	for _, c := range b {
		if c == 0 {
			return false
		}
	}
	return true
}

func toolFileList(path string) proto.ToolResult {
	if path == "" {
		path = "."
	}
	entries, err := os.ReadDir(path)
	if err != nil {
		return errResult("file_list: %v", err)
	}
	var sb strings.Builder
	for _, e := range entries {
		kind := "file"
		if e.IsDir() {
			kind = "dir"
		}
		size := int64(-1)
		if info, err := e.Info(); err == nil {
			size = info.Size()
		}
		fmt.Fprintf(&sb, "%s\t%d\t%s\n", kind, size, e.Name())
	}
	return textResult(sb.String())
}

func toolFileWrite(path, content string) proto.ToolResult {
	if path == "" {
		return errResult("file_write: empty path")
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		return errResult("file_write: %v", err)
	}
	return textResult(fmt.Sprintf("wrote %d bytes to %s", len(content), path))
}
