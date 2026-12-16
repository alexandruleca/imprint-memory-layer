package cmd

import (
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/instructions"
	"github.com/hunter/imprint/internal/jsonutil"
	"github.com/hunter/imprint/internal/platform"
)

func openCodeHome(t *testing.T) string {
	t.Helper()
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("XDG_CONFIG_HOME", "")
	t.Setenv("XDG_DATA_HOME", "")
	t.Setenv("OPENCODE_CONFIG_DIR", "")
	t.Setenv("PATH", "")
	return home
}

// OpenCode gets a local MCP server and a listed instructions file in its
// global opencode.json, and a plugin that learns idle sessions; AGENTS.md is
// left alone, and disconnect removes exactly what setup added (ADR 0124).
func TestSetupOpenCodeRegistersServerInstructionsAndPlugin(t *testing.T) {
	home := openCodeHome(t)
	project := filepath.Join(home, "runtime")
	runtime := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
	backend := func() backendPaths { return runtime }

	// Not installed: nothing is written.
	SetupOpenCode(backend)
	if entries, _ := os.ReadDir(home); len(entries) != 0 {
		t.Fatalf("setup without OpenCode wrote %v", entries)
	}

	configDir := filepath.Join(home, ".config", "opencode")
	config := filepath.Join(configDir, "opencode.json")
	if platform.OpenCodeConfigPath() != config || platform.OpenCodeDataDir() != filepath.Join(home, ".local", "share", "opencode") {
		t.Fatalf("paths: %s, %s", platform.OpenCodeConfigPath(), platform.OpenCodeDataDir())
	}
	if err := os.MkdirAll(configDir, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(config, []byte(`{"$schema":"https://opencode.ai/config.json","instructions":["mine.md"],`+
		`"mcp":{"other":{"type":"remote","url":"https://example.com"}}}`), 0o600); err != nil {
		t.Fatal(err)
	}

	SetupOpenCode(backend)
	first, _ := os.ReadFile(config)
	SetupOpenCode(backend)
	second, _ := os.ReadFile(config)
	if string(first) != string(second) {
		t.Fatal("setup is not idempotent")
	}
	data, err := jsonutil.ReadJSON(config)
	if err != nil {
		t.Fatal(err)
	}
	servers := data["mcp"].(map[string]any)
	entry := servers["imprint"].(map[string]any)
	command, _ := entry["command"].([]any)
	if entry["type"] != "local" || !slices.Equal(command, append([]any{runtime.VenvPython}, mcpServerArgs()...)) || servers["other"] == nil {
		t.Fatalf("config = %v", data)
	}
	rule := platform.OpenCodeRulePath()
	if list := data["instructions"].([]any); !slices.Equal(list, []any{"mine.md", rule}) {
		t.Fatalf("instructions = %v", list)
	}
	if content, _ := os.ReadFile(rule); string(content) != instructions.Rule("opencode", false) || strings.Contains(string(content), "mcp__imprint__") {
		t.Fatalf("rule = %q", content)
	}
	plugin, _ := os.ReadFile(platform.OpenCodePluginPath())
	if !strings.Contains(string(plugin), "opencode-idle") || !strings.Contains(string(plugin), "hook_entry.py") {
		t.Fatalf("plugin = %s", plugin)
	}
	if _, err := os.Stat(filepath.Join(configDir, "AGENTS.md")); !os.IsNotExist(err) {
		t.Fatal("setup wrote AGENTS.md, which would hide ~/.claude/CLAUDE.md from OpenCode")
	}
	selected, _ := selectClients("opencode")
	if ok, err := isConnected(selected[0], project); err != nil || !ok {
		t.Fatalf("connected = %v, %v", ok, err)
	}

	if err := disconnectClients(selected, project); err != nil {
		t.Fatal(err)
	}
	if ok, _ := isConnected(selected[0], project); ok {
		t.Fatal("disconnect left OpenCode connected")
	}
	data, _ = jsonutil.ReadJSON(config)
	if list := data["instructions"].([]any); !slices.Equal(list, []any{"mine.md"}) || data["mcp"].(map[string]any)["other"] == nil {
		t.Fatalf("disconnect changed the user's config: %v", data)
	}
	for _, path := range []string{rule, platform.OpenCodePluginPath()} {
		if _, err := os.Stat(path); !os.IsNotExist(err) {
			t.Fatalf("disconnect left %s", path)
		}
	}
}

// OpenCode 2 also reads servers under "mcp.servers", where `opencode mcp add`
// writes them: an Imprint entry there counts as connected, and disconnect
// removes it without touching the other servers or another runtime's entry.
func TestOpenCodeServersLayoutIsReadAndCleaned(t *testing.T) {
	home := openCodeHome(t)
	project := filepath.Join(home, "runtime")
	configDir := filepath.Join(home, ".config", "opencode")
	config := filepath.Join(configDir, "opencode.json")
	if err := os.MkdirAll(configDir, 0o700); err != nil {
		t.Fatal(err)
	}
	write := func(entry string) {
		t.Helper()
		if err := os.WriteFile(config, []byte(`{"mcp":{"servers":{"imprint":`+entry+`,`+
			`"other":{"type":"local","command":["other-mcp"]}}}}`), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	ours := `{"type":"local","command":["` + filepath.ToSlash(filepath.Join(project, "python")) + `","-m","imprint"]}`
	selected, _ := selectClients("opencode")

	write(ours)
	if ok, err := isConnected(selected[0], project); err != nil || !ok {
		t.Fatalf("connected = %v, %v", ok, err)
	}
	if err := disconnectClients(selected, project); err != nil {
		t.Fatal(err)
	}
	data, _ := jsonutil.ReadJSON(config)
	servers := data["mcp"].(map[string]any)["servers"].(map[string]any)
	if _, left := servers["imprint"]; left || servers["other"] == nil {
		t.Fatalf("after disconnect: %v", servers)
	}
	if ok, _ := isConnected(selected[0], project); ok {
		t.Fatal("disconnect left OpenCode connected")
	}

	write(`{"type":"local","command":["/elsewhere/python","-m","imprint"]}`)
	if ok, _ := isConnected(selected[0], project); ok {
		t.Fatal("another runtime's entry counts as connected")
	}
	if err := disconnectClients(selected, project); err != nil {
		t.Fatal(err)
	}
	data, _ = jsonutil.ReadJSON(config)
	if data["mcp"].(map[string]any)["servers"].(map[string]any)["imprint"] == nil {
		t.Fatal("disconnect removed another runtime's entry")
	}
}

// The plugin loads in both major versions of OpenCode: 2 takes a default
// export with an id and setup(), 1 takes server(). Version 2 tells every
// plugin instance about every session, and only the one in the session's own
// directory hands it over.
func TestOpenCodePluginHandsOverSessionsInBothVersions(t *testing.T) {
	node, err := exec.LookPath("node")
	if err != nil {
		t.Skip("node is not installed")
	}
	dir := t.TempDir()
	write := func(name, content string) string {
		path := filepath.Join(dir, name)
		if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
		return path
	}
	hook := write("hook.mjs", `import { appendFileSync, readFileSync } from "node:fs"
appendFileSync(process.argv[2], readFileSync(0, "utf8") + "\n")
`)
	handed := filepath.Join(dir, "handed.log")
	write("imprint.mjs", openCodePlugin("", node, hook, handed))
	host := write("host.mjs", `import plugin from "./imprint.mjs"
const sessions = { one: "/a", two: "/b" }
const cleanups = []
for (const directory of ["/a", "/b"]) {
  cleanups.push(await plugin.setup({
    location: { directory },
    session: { get: async ({ sessionID }) => {
      if (!sessions[sessionID]) throw new Error("no such session")
      return { location: { directory: sessions[sessionID] } }
    } },
    event: { async *subscribe({ types }) {
      for (const [type, sessionID] of [["session.execution.started", "started"], ["session.execution.succeeded", "gone"],
        ["session.execution.succeeded", "one"], ["session.execution.interrupted", "two"]])
        if (types.includes(type)) yield { type, data: { sessionID } }
    } },
  }))
}
const { event } = await plugin.server({ directory: "/c" })
await event({ event: { type: "session.status", properties: { sessionID: "busy", status: { type: "busy" } } } })
await event({ event: { type: "session.status", properties: { sessionID: "three", status: { type: "idle" } } } })
await event({ event: { type: "session.idle", properties: { sessionID: "three" } } })
setTimeout(() => cleanups.forEach((stop) => stop()), 50)
if (plugin.id !== "imprint") throw new Error("id: " + plugin.id)
`)
	if out, err := exec.Command(node, host).CombinedOutput(); err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	want := []string{`{"session_id":"one","cwd":"/a"}`, `{"session_id":"three","cwd":"/c"}`, `{"session_id":"two","cwd":"/b"}`}
	var got []string
	// The hooks are detached, so they may finish after the host.
	for deadline := time.Now().Add(20 * time.Second); time.Now().Before(deadline); time.Sleep(50 * time.Millisecond) {
		content, _ := os.ReadFile(handed)
		if got = strings.Fields(string(content)); len(got) >= len(want) {
			break
		}
	}
	slices.Sort(got)
	if !slices.Equal(got, want) {
		t.Fatalf("handed over %v, want %v", got, want)
	}
}

// The plugin adds what a session's Istaryo server prepared to the result of
// its next completed call, once and to that session only, and stamps each
// call, so that the server leaves the telling to it (ADR 0475). Istaryo's own
// tools run inside OpenCode's Code Mode: an inner call's result stays as it is.
func TestOpenCodePluginTellsASessionWhatWaits(t *testing.T) {
	node, err := exec.LookPath("node")
	if err != nil {
		t.Skip("node is not installed")
	}
	dir := t.TempDir()
	data := filepath.Join(dir, "user's data")
	folder := filepath.Join(data, "prompt-notices")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	write := func(path, content string) {
		t.Helper()
		if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write(filepath.Join(folder, "ses_0one11111111.notice"), `"New comment: use \"blue\""`)
	write(filepath.Join(folder, "ses_0two22222222.notice"), `"For the other session"`)
	write(filepath.Join(dir, "imprint.mjs"), openCodePlugin(data, node))
	host := filepath.Join(dir, "host.mjs")
	write(host, `import plugin from "./imprint.mjs"
import { existsSync, readFileSync } from "node:fs"
const hooks = {}
const parents = {}
const stop = await plugin.setup({
  location: { directory: "/a" },
  event: { async *subscribe() {} },
  session: { get: async ({ sessionID }) => ({ parentID: parents[sessionID] }) },
  tool: { hook: async (name, run) => { hooks[name] = run } },
})
const folder = process.argv[2] + "/"
const stamps = new Set()
async function call(sessionID, event = {}) {
  const e = { tool: "shell", sessionID, codemode: false, status: "completed", result: { content: "done" }, ...event }
  await hooks["execute.before"](e)
  if (existsSync(folder + sessionID + ".hook")) stamps.add(readFileSync(folder + sessionID + ".hook", "utf8"))
  hooks["execute.after"](e)
  return e.result
}
const one = "ses_0one11111111"
console.log(JSON.stringify([
  await call(one, { codemode: true }), await call(one, { status: "error", result: undefined }) ?? null,
  await call(one, { result: { content: [{ type: "text", text: "ok" }], title: "kept" } }), await call(one), await call("../../etc/passwd"),
]))
console.log(stamps.size, existsSync(folder + "ses_0two22222222.notice"), readFileSync(folder + one + ".notice-by", "utf8"))
stop()
`)
	out, err := exec.Command(node, host, folder).CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	want := `[{"content":"done"},null,{"content":[{"type":"text","text":"ok"},{"type":"text","text":"New comment: use \"blue\""}],"title":"kept"},{"content":"done"},{"content":"done"}]` +
		"\n4 true PostToolUse\n"
	if string(out) != want {
		t.Fatalf("plugin said:\n%s\nwant\n%s", out, want)
	}
}

// A subagent's session acts as the one it works for, however deep: the plugin
// leaves that one's id for Istaryo's server, which is told only the calling
// session, and stamps that one. What waits for it is not told to the subagent
// (ADR 0475).
func TestOpenCodePluginNamesTheSessionASubagentWorksFor(t *testing.T) {
	node, err := exec.LookPath("node")
	if err != nil {
		t.Skip("node is not installed")
	}
	dir := t.TempDir()
	folder := filepath.Join(dir, "prompt-notices")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	host := filepath.Join(dir, "host.mjs")
	for path, content := range map[string]string{
		filepath.Join(folder, "ses_0main1111111.notice"): `"For the main session"`,
		filepath.Join(dir, "imprint.mjs"):                openCodePlugin(dir, node),
		host: `import plugin from "./imprint.mjs"
import { readdirSync, readFileSync } from "node:fs"
const hooks = {}, asked = []
const parents = { ses_0grandchild1: "ses_0child111111", ses_0child111111: "ses_0main1111111" }
let failing = true
const stop = await plugin.setup({
  location: { directory: "/a" },
  event: { async *subscribe() {} },
  session: { get: async ({ sessionID }) => { asked.push(sessionID); if (failing) throw new Error("busy"); return { parentID: parents[sessionID] } } },
  tool: { hook: async (name, run) => { hooks[name] = run } },
})
async function call(sessionID) {
  const e = { tool: "shell", sessionID, codemode: false, status: "completed", result: { content: "done" } }
  await hooks["execute.before"](e)
  await hooks["execute.after"](e)
  return JSON.stringify(e.result.content)
}
const left = () => readdirSync(process.argv[2]).filter((name) => !name.endsWith(".notice")).sort().join(" ")
console.log(await call("ses_0grandchild1"), left())
failing = false
console.log(await call("ses_0grandchild1"), await call("ses_0child111111"), left())
console.log(readFileSync(process.argv[2] + "/ses_0grandchild1.root", "utf8"), readFileSync(process.argv[2] + "/ses_0child111111.root", "utf8"))
const before = asked.length
console.log(await call("ses_0child111111"), await call("ses_0main1111111"), asked.length - before)
stop()
`} {
		if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	out, err := exec.Command(node, host, folder).CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	want := `"done" ses_0grandchild1.hook
"done" "done" ses_0child111111.root ses_0grandchild1.hook ses_0grandchild1.root ses_0main1111111.hook
ses_0main1111111 ses_0main1111111
"done" [{"type":"text","text":"done"},{"type":"text","text":"For the main session"}] 1
`
	if string(out) != want {
		t.Fatalf("plugin said:\n%s\nwant\n%s", out, want)
	}
}
