package cmd

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/hunter/imprint/internal/instructions"
	"github.com/hunter/imprint/internal/tomlutil"
)

func TestClaudeDesktopSpecPinsFullToolProfile(t *testing.T) {
	spec := buildClaudeDesktopSpec(backendPaths{
		ProjectDir: "/proj",
		VenvPython: "/venv/bin/python",
		DataDir:    "/proj/data",
	})
	if spec == nil {
		t.Skip("Claude Desktop spec unavailable without a WSL distro name")
	}
	if env, _ := spec["env"].(map[string]any); env != nil {
		if env["IMPRINT_MCP_TOOLS"] != "full" {
			t.Fatalf("IMPRINT_MCP_TOOLS=%v, want full", env["IMPRINT_MCP_TOOLS"])
		}
		return
	}
	args, _ := spec["args"].([]any)
	for _, arg := range args {
		if arg == "IMPRINT_MCP_TOOLS=full" {
			return
		}
	}
	t.Fatalf("WSL Claude Desktop args missing IMPRINT_MCP_TOOLS=full: %v", args)
}

func TestCodexRegistrationForwardsDispatchEnvVars(t *testing.T) {
	home := t.TempDir()
	codex := filepath.Join(home, ".codex")
	if err := os.MkdirAll(codex, 0755); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(codex, "config.toml")
	spec := map[string]any{
		"command": "/venv/bin/python",
		"args":    []any{"-m", "imprint"},
		"env": map[string]any{
			"PYTHONPATH":       "/proj",
			"IMPRINT_DATA_DIR": "/proj/data",
		},
		"env_vars": []any{"IMPRINT_WORKSPACE", "IMPRINT_DISPATCH_RUN", "IMPRINT_DISPATCH_DEADLINE"},
	}
	if _, err := tomlutil.EnsureMCPServer(path, "imprint", spec); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	content := string(data)
	want := `env_vars = ["IMPRINT_DISPATCH_DEADLINE", "IMPRINT_DISPATCH_RUN", "IMPRINT_WORKSPACE"]`
	if !strings.Contains(content, want) {
		t.Fatalf("missing %q in:\n%s", want, content)
	}
}

func TestCoreGuidanceNamesOnlyCoreTools(t *testing.T) {
	hidden := []string{"file_chunks", "neighbors", "graph_scope", "ingest_content", "use_workspace"}
	for _, label := range []struct {
		name string
		text string
	}{
		{"ImprintBase", instructions.ImprintBase},
		{"DesktopProfileSnippet", instructions.DesktopProfileSnippet},
		{"ClineRule", instructions.ClineRule},
	} {
		for _, tool := range hidden {
			if strings.Contains(label.text, tool) {
				t.Errorf("%s still names hidden tool %s", label.name, tool)
			}
		}
		for _, tool := range []string{"get_memory", "read_source", "store"} {
			if !strings.Contains(label.text, tool) {
				t.Errorf("%s missing %s", label.name, tool)
			}
		}
	}
}
