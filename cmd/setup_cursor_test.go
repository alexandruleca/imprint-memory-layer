package cmd

import (
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"testing"

	"github.com/hunter/imprint/internal/hooks"
	"github.com/hunter/imprint/internal/instructions"
	"github.com/hunter/imprint/internal/jsonutil"
	"github.com/hunter/imprint/internal/platform"
)

// Cursor's hooks (ADR 0236): the same set on every platform, written beside
// the user's own, replacing what an earlier release wrote, unchanged by a
// second setup. Outside Windows each command is the one Claude Code gets for
// the same event, so Cursor, which also runs Claude Code's hooks, drops
// Claude Code's copies.
func TestCursorSetupWritesItsHooksBesideTheUsersOwn(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("IMPRINT_INSTRUCTIONS_FULL_RULES", "")
	project := filepath.Join(t.TempDir(), "runtime")
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, ".venv", "bin", "python"), DataDir: filepath.Join(project, "data")}
	hp := hooks.Paths{ProjectDir: bp.ProjectDir, VenvPython: bp.VenvPython, DataDir: bp.DataDir}
	hooksFile := platform.CursorHooksPath()
	earlier := func(action string) string {
		return "'" + bp.VenvPython + "' '" + filepath.Join(project, "imprint", "hook_entry.py") + "' " + action + " '" + bp.DataDir + "'"
	}
	fixture, _ := json.Marshal(map[string]any{"version": 1, "hooks": map[string]any{
		"stop":       []any{map[string]any{"command": "./mine.sh"}},
		"preCompact": []any{map[string]any{"command": earlier("cursor-pre-compact")}},
		"preToolUse": []any{map[string]any{"command": earlier("pre-read"), "matcher": "Read|Grep"}},
	}})
	writeCleanupFixture(t, hooksFile, string(fixture))

	SetupCursor(func() backendPaths { return bp })
	first, err := os.ReadFile(hooksFile)
	if err != nil {
		t.Fatal(err)
	}
	SetupCursor(func() backendPaths { return bp })
	if again, _ := os.ReadFile(hooksFile); string(again) != string(first) {
		t.Fatalf("a second setup changed hooks.json:\n%s\n%s", first, again)
	}
	data, err := jsonutil.ReadJSON(hooksFile)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string][]map[string]any{
		"sessionStart": {{"command": hooks.CursorSessionStartCommand(hp)}},
		"preCompact":   {{"command": hooks.CursorPreCompactCommand(hp)}},
		"postToolUse": {{"command": hooks.CursorPostSearchCommand(hp), "matcher": "MCP:search"},
			{"command": hooks.CursorPostReadCommand(hp), "matcher": "Read|Grep"}},
		"stop":       {{"command": "./mine.sh"}, {"command": hooks.CursorStopCommand(hp)}},
		"sessionEnd": {{"command": hooks.CursorStopCommand(hp)}},
		// Cursor's prompt waits for these, bounded by their timeout (ADR 0277).
		"beforeShellExecution": {{"command": hooks.CursorApprovalCommand(hp), "timeout": hooks.CursorApprovalTimeout}},
		"beforeMCPExecution":   {{"command": hooks.CursorApprovalCommand(hp), "timeout": hooks.CursorApprovalTimeout}},
	}
	if runtime.GOOS != "windows" { // where a shell runs them (ADR 0462)
		notices := func(event string) string { return hooks.ToolNoticesCommand(hp, event) }
		want["postToolUse"] = append(want["postToolUse"], map[string]any{"command": notices("PostToolUse"), "timeout": 5})
		want["postToolUseFailure"] = []map[string]any{{"command": notices("PostToolUseFailure"), "timeout": 5}}
		want["preToolUse"] = []map[string]any{{"command": notices("PreToolUse"), "matcher": "^MCP:", "timeout": 5}}
	}
	got, _ := json.Marshal(data["hooks"])
	wanted, _ := json.Marshal(want)
	if string(got) != string(wanted) {
		t.Fatalf("hooks.json = %s\nwant %s", got, wanted)
	}

	if runtime.GOOS == "windows" {
		return // Cursor runs hooks in PowerShell there and Claude Code in Git Bash: the hook tells them apart.
	}
	// Cursor's names for Claude Code's events (its loader's mapping, checked with Cursor CLI 2026.11.22).
	events := map[string]string{"SessionStart": "sessionStart", "PreCompact": "preCompact", "PostToolUse": "postToolUse",
		"PostToolUseFailure": "postToolUseFailure", "Stop": "stop"}
	for _, spec := range claudeCodeHooks(hp, true) {
		event, ok := events[spec.event]
		if !ok {
			continue // The prompt's notice hook among them: the script says nothing to Cursor there.
		}
		found := false
		for _, entry := range want[event] {
			found = found || entry["command"] == spec.command
		}
		if !found {
			t.Errorf("Claude Code's %s hook %q has no identical Cursor %s hook, so Cursor would run both", spec.event, spec.command, event)
		}
	}
}

// Cursor CLI starts stdio MCP servers with a reduced environment, so Imprint's
// entry forwards the session's workspace pin and Dispatcher run marker through
// ${env:…} references (ADR 0264). Setup adds them to an earlier entry, keeps the
// user's own variables and other servers, and a second setup changes nothing.
func TestCursorMCPEntryForwardsTheSessionsImprintVariables(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("IMPRINT_INSTRUCTIONS_FULL_RULES", "")
	project := filepath.Join(t.TempDir(), "runtime")
	bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, ".venv", "bin", "python"), DataDir: filepath.Join(project, "data")}
	registry := platform.CursorMCPPath()
	earlier, _ := json.Marshal(map[string]any{"mcpServers": map[string]any{
		"other": map[string]any{"command": "keep-other"},
		"imprint": map[string]any{"command": bp.VenvPython, "args": []any{"-m", "imprint"},
			"env": map[string]any{"PYTHONPATH": project, "IMPRINT_DATA_DIR": bp.DataDir, "MY_VAR": "mine"}},
	}})
	writeCleanupFixture(t, registry, string(earlier))

	SetupCursor(func() backendPaths { return bp })
	first, err := os.ReadFile(registry)
	if err != nil {
		t.Fatal(err)
	}
	SetupCursor(func() backendPaths { return bp })
	if again, _ := os.ReadFile(registry); string(again) != string(first) {
		t.Fatalf("a second setup changed mcp.json:\n%s\n%s", first, again)
	}
	data, err := jsonutil.ReadJSON(registry)
	if err != nil {
		t.Fatal(err)
	}
	servers := data["mcpServers"].(map[string]any)
	entry := servers["imprint"].(map[string]any)
	got, _ := json.Marshal(entry["env"])
	want, _ := json.Marshal(map[string]any{
		"IMPRINT_DATA_DIR":     bp.DataDir,
		"IMPRINT_DISPATCH_RUN": "${env:IMPRINT_DISPATCH_RUN}",
		"IMPRINT_WORKSPACE":    "${env:IMPRINT_WORKSPACE}",
		"MY_VAR":               "mine",
		"PYTHONPATH":           project,
	})
	if string(got) != string(want) || servers["other"] == nil {
		t.Fatalf("mcp.json = %s\nwant env %s", first, want)
	}
}

// The rule's place before ADR 0446 is emptied, but only a text this release
// writes is deleted there; anything else is kept as a backup.
func TestCursorsFormerRuleIsDeletedOnlyWhenItIsIstaryos(t *testing.T) {
	for name, c := range map[string]struct {
		content string
		kept    bool
	}{
		"the full rule":     {instructions.CursorRule, false},
		"the short rule":    {instructions.Rule("cursor", false), false},
		"changed by a hand": {instructions.CursorRule + "\nAlways answer in Latin.\n", true},
		"someone else's":    {"My own rule.\n", true},
	} {
		t.Run(name, func(t *testing.T) {
			home := t.TempDir()
			t.Setenv("HOME", home)
			t.Setenv("USERPROFILE", home)
			t.Setenv("IMPRINT_INSTRUCTIONS_FULL_RULES", "")
			project := filepath.Join(home, "runtime")
			bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
			former := platform.CursorFormerRulePath()
			writeCleanupFixture(t, former, c.content)
			for range 2 {
				SetupCursor(func() backendPaths { return bp })
			}
			if exists(former) || !exists(platform.CursorRulePath()) {
				t.Fatal("the former rule remains, or the new one is missing")
			}
			backups, _ := filepath.Glob(former + ".imprint-*.bak")
			if !c.kept {
				if len(backups) != 0 {
					t.Fatalf("a text of this release was kept: %v", backups)
				}
			} else if len(backups) != 1 || readFile(t, backups[0]) != c.content {
				t.Fatalf("kept %v, want one copy of the person's text", backups)
			}
		})
	}
}
