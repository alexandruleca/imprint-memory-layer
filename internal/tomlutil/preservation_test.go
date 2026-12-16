package tomlutil

import (
	"github.com/pelletier/go-toml/v2"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestSetupPreservesCustomOptionsAndNestedEnvironment(t *testing.T) {
	path := filepath.Join(t.TempDir(), "config.toml")
	original := `# unrelated preference
model = "example"
[mcp_servers.other]
command = "other"
[mcp_servers.imprint] # owned server
command = "old"
args = [
 "-m", "imprint",
]
startup_timeout_sec = 75
enabled = false
[mcp_servers.imprint.env]
CUSTOM_TOKEN = "keep"
PYTHONPATH = "old"
[mcp_servers.imprint.tools.search]
approval_mode = "prompt"
[features]
custom = true
`
	if err := os.WriteFile(path, []byte(original), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := EnsureMCPServer(path, "imprint", spec("/new/python")); err != nil {
		t.Fatal(err)
	}
	content, _ := os.ReadFile(path)
	var parsed map[string]any
	if err := toml.Unmarshal(content, &parsed); err != nil {
		t.Fatal(err)
	}
	server := parsed["mcp_servers"].(map[string]any)["imprint"].(map[string]any)
	if server["startup_timeout_sec"] != int64(75) || server["enabled"] != false {
		t.Fatalf("lost custom server options: %v", server)
	}
	if server["env"].(map[string]any)["CUSTOM_TOKEN"] != "keep" {
		t.Fatal("lost custom environment")
	}
	if !strings.Contains(string(content), "# unrelated preference") || !strings.Contains(string(content), "[mcp_servers.other]") {
		t.Fatal("changed unrelated configuration")
	}
	changed, err := EnsureMCPServer(path, "imprint", spec("/new/python"))
	if err != nil || changed {
		t.Fatalf("not idempotent: %v %v", changed, err)
	}
	backups, _ := filepath.Glob(path + ".imprint-*.bak")
	if len(backups) != 1 {
		t.Fatalf("expected one recoverable original, got %d", len(backups))
	}
	if _, err := RemoveMCPServer(path, "imprint"); err != nil {
		t.Fatal(err)
	}
	removed, _ := os.ReadFile(path)
	if strings.Contains(string(removed), "mcp_servers.imprint") {
		t.Fatal("orphaned owned subtable")
	}
}

// What a person wrote below the owned table stays through a reconnect and a
// disconnect, such as a server they commented out.
func TestCommentsBelowTheOwnedTableAreKept(t *testing.T) {
	const mine = `
# Off until the new key comes.
# [mcp_servers.own]
# command = "own"
`
	for name, c := range map[string]struct{ owned, after string }{
		"at the end":         {"[mcp_servers.imprint]\ncommand = \"old\"\n# inside\nargs = [\n  # first\n  \"-m\",\n]\n", ""},
		"before a table":     {"[mcp_servers.imprint]\ncommand = \"old\"\n", "\n[features]\ncustom = true\n"},
		"below nested ones":  {"[mcp_servers.imprint]\ncommand = \"old\"\n\n[mcp_servers.imprint.tools]\n\n[mcp_servers.imprint.tools.search]\napproval_mode = \"prompt\"\n", "\n[features]\ncustom = true\n"},
		"between nested too": {"[mcp_servers.imprint]\ncommand = \"old\"\n\n# Ask first.\n[mcp_servers.imprint.tools.search]\napproval_mode = \"prompt\"\n", ""},
	} {
		t.Run(name, func(t *testing.T) {
			path := filepath.Join(t.TempDir(), "config.toml")
			if err := os.WriteFile(path, []byte("model = \"example\"\n\n"+c.owned+mine+c.after), 0o600); err != nil {
				t.Fatal(err)
			}
			for i, want := range []bool{true, false} {
				if changed, err := EnsureMCPServer(path, "imprint", spec("/new/python")); err != nil || changed != want {
					t.Fatalf("connect %d changed the file: %v %v", i+1, changed, err)
				}
			}
			connected, _ := os.ReadFile(path)
			if _, err := RemoveMCPServer(path, "imprint"); err != nil {
				t.Fatal(err)
			}
			removed, _ := os.ReadFile(path)
			for step, content := range map[string]string{"connect": string(connected), "disconnect": string(removed)} {
				if !strings.Contains(content, mine+c.after) {
					t.Errorf("after %s the person's lines are gone:\n%s", step, content)
				}
				if strings.Contains(c.owned, "# Ask first.") && !strings.Contains(content, "# Ask first.") {
					t.Errorf("after %s the comment between the owned tables is gone:\n%s", step, content)
				}
			}
			if strings.Contains(string(removed), "\n[mcp_servers.imprint") {
				t.Errorf("the owned table remains:\n%s", removed)
			}
		})
	}
}

func TestMalformedConfigIsNotOverwritten(t *testing.T) {
	path := filepath.Join(t.TempDir(), "config.toml")
	original := []byte("[broken\nsecret = 'keep'\n")
	if err := os.WriteFile(path, original, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := EnsureMCPServer(path, "imprint", spec("/python")); err == nil {
		t.Fatal("accepted invalid TOML")
	}
	actual, _ := os.ReadFile(path)
	if string(actual) != string(original) {
		t.Fatal("overwrote malformed config")
	}
}
