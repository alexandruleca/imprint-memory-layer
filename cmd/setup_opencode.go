package cmd

import (
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"slices"

	"github.com/hunter/imprint/internal/configfile"
	"github.com/hunter/imprint/internal/jsonutil"
	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
)

// SetupOpenCode registers Imprint with OpenCode (ADR 0124): a local MCP
// server under "mcp" in the global opencode.json, Imprint's instructions file
// listed in its "instructions", and a plugin that learns a session when it
// goes idle, as the Stop hook does for Claude Code. Its rules are not written
// into OpenCode's AGENTS.md: creating that file would stop OpenCode reading
// ~/.claude/CLAUDE.md in its place.
func SetupOpenCode(backend func() backendPaths) {
	if !openCodeInstalled() {
		output.Warn("OpenCode not detected (no " + platform.OpenCodeConfigDir() + ", no " + platform.OpenCodeDataDir() + " and no opencode command). Skipping.")
		return
	}
	setupHostsRan++

	bp := backend()
	config, rule, plugin := platform.OpenCodeConfigPath(), platform.OpenCodeRulePath(), platform.OpenCodePluginPath()

	output.Info("Checking OpenCode MCP registration...")
	added, err := jsonutil.EnsureMCPServerNested(config, []string{"mcp"}, "imprint", openCodeServer(append([]any{bp.VenvPython}, mcpServerArgs()...),
		map[string]any{"PYTHONPATH": bp.ProjectDir, "IMPRINT_DATA_DIR": bp.DataDir}))
	if err != nil {
		output.Fail("Could not update " + config + ": " + err.Error())
	} else if added {
		output.Success("Registered imprint MCP server in " + config)
	} else {
		output.Skip("imprint MCP server already registered in " + config)
	}

	output.Info("Checking OpenCode instructions...")
	text := rulesFor("opencode", bp.DataDir)
	if existing, err := os.ReadFile(rule); err == nil && string(existing) == text {
		output.Skip("OpenCode instructions already up to date at " + rule)
	} else if err := configfile.Write(rule, []byte(text)); err != nil {
		output.Fail("Could not write " + rule + ": " + err.Error())
	} else {
		output.Success("Wrote OpenCode instructions to " + rule)
	}
	if listed, err := ensureOpenCodeInstruction(config, rule); err != nil {
		output.Fail("Could not list " + rule + " in " + config + ": " + err.Error())
	} else if listed {
		output.Success("Listed " + rule + " in " + config + " instructions")
	}

	output.Info("Checking OpenCode plugin...")
	script := openCodePlugin(bp.DataDir, bp.VenvPython, filepath.Join(bp.ProjectDir, "imprint", "hook_entry.py"), "opencode-idle", bp.DataDir)
	if existing, err := os.ReadFile(plugin); err == nil && string(existing) == script {
		output.Skip("OpenCode plugin already up to date at " + plugin)
	} else if err := configfile.Write(plugin, []byte(script)); err != nil {
		output.Fail("Could not write " + plugin + ": " + err.Error())
	} else {
		output.Success("Wrote OpenCode plugin to " + plugin)
	}

	output.Header("═══ Istaryo → OpenCode setup complete ═══")
	venvPythonVer, _ := runner.RunCapture(bp.VenvPython, "--version")
	if venvPythonVer != "" {
		output.Info("Python:     " + venvPythonVer + " (" + bp.VenvPython + ")")
	}
	output.Info("Data:       " + bp.DataDir)
	output.Info("MCP config: " + config)
	output.Info("Rule:       " + rule)
	output.Info("Plugin:     " + plugin + " (learns a session when it goes idle, tells a working one what waits for it)")
	output.Info("Next steps:")
	output.Info("  1. Restart any running opencode session to pick up the MCP server and plugin")
	output.Info("  2. Run 'opencode mcp list' to confirm imprint is listed")
	output.Info("  3. Use 'istaryo learn' to learn existing OpenCode sessions")
}

// openCodeInstalled: OpenCode's config or data directory exists once it has
// run; the command exists once it is installed.
func openCodeInstalled() bool {
	if platform.DirExists(platform.OpenCodeConfigDir()) || platform.DirExists(platform.OpenCodeDataDir()) {
		return true
	}
	_, err := exec.LookPath("opencode")
	return err == nil
}

// openCodeServer is Imprint's entry in OpenCode's "mcp" table: a local server
// whose command is one array, with its environment under "environment".
func openCodeServer(command []any, environment map[string]any) map[string]any {
	return map[string]any{"type": "local", "command": command, "environment": environment, "enabled": true}
}

// ensureOpenCodeInstruction lists path in config's "instructions" array,
// keeping the user's entries. It reports whether it changed the file.
func ensureOpenCodeInstruction(config, path string) (bool, error) {
	doc, err := jsonutil.ReadJSON(config)
	if os.IsNotExist(err) {
		doc = map[string]any{}
	} else if err != nil {
		return false, err
	}
	list, _ := doc["instructions"].([]any)
	if slices.Contains(list, any(path)) {
		return false, nil
	}
	doc["instructions"] = append(list, path)
	return true, jsonutil.WriteJSON(config, doc)
}

// removeOpenCodeInstruction drops path from config's "instructions" array.
func removeOpenCodeInstruction(config, path string) error {
	doc, err := jsonutil.ReadJSON(config)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	list, _ := doc["instructions"].([]any)
	kept := slices.DeleteFunc(slices.Clone(list), func(entry any) bool { return entry == any(path) })
	if len(kept) == len(list) {
		return nil
	}
	if len(kept) == 0 {
		delete(doc, "instructions")
	} else {
		doc["instructions"] = kept
	}
	return jsonutil.WriteJSON(config, doc)
}

// openCodePlugin is Imprint's OpenCode plugin. When a session goes idle it
// hands {"session_id", "cwd"} to command, the hook entry point's
// opencode-idle here or through a WSL profile's launcher, which starts the
// detached learner (ADR 0077) that exports and learns the session once it
// has settled. The default export has the shape both major versions load:
// OpenCode 2 calls setup and reports the end of a turn as
// session.execution.*, OpenCode 1 (from 1.18.29) calls server and reports
// session.idle or session.status. One session is handed over at most once
// every few seconds; the learner coalesces the rest.
//
// In OpenCode 2 it also adds to a tool's result what the session's Istaryo
// server prepared for it in data, as the other clients' notice hooks do (ADR
// 0475). Istaryo's own tools run inside OpenCode's Code Mode, whose one
// result the model sees, so the text goes there and not into an inner call's.
// data is the runtime's folder as this setup names it; inside WSL that is a
// Windows path, which the plugin translates. OpenCode 1 tells an MCP server
// no session, so there the replies carry the notices.
func openCodePlugin(data, command string, args ...string) string {
	quote := func(value any) string {
		data, _ := json.Marshal(value)
		return string(data)
	}
	return `// Istaryo: learn each OpenCode session when it goes idle, and tell a working
// one what waits for it. Generated by istaryo setup; istaryo disconnect removes it.
import { execFileSync, spawn } from "node:child_process"
import { readFileSync, renameSync, rmSync, writeFileSync } from "node:fs"

const DATA = ` + quote(data) + `
const COMMAND = ` + quote(command) + `
const ARGS = ` + quote(args) + `
const handed = new Map()

function learn(sessionID, cwd) {
  const now = Date.now()
  if (now - (handed.get(sessionID) ?? 0) < 5000) return
  handed.set(sessionID, now)
  try {
    const child = spawn(COMMAND, ARGS, {
      detached: true,
      stdio: ["pipe", "ignore", "ignore"],
      windowsHide: true,
    })
    child.on("error", () => {})
    child.stdin.on("error", () => {})
    child.stdin.end(JSON.stringify({ session_id: sessionID, cwd }))
    child.unref()
  } catch {}
}

// The folder where Istaryo's servers leave what each session should hear.
let folder
function notices() {
  if (folder === undefined) {
    folder = ""
    try {
      const windows = process.platform !== "win32" && /^[A-Za-z]:[\\/]/.test(DATA)
      folder = (windows ? execFileSync("wslpath", ["-u", DATA], { encoding: "utf8" }).trim() : DATA) + "/prompt-notices/"
    } catch {}
  }
  return folder
}

const named = (sessionID) => notices() && /^[A-Za-z0-9_-]{8,128}$/.test(sessionID)

// The session that a subagent's session works for; any other is its own.
const roots = new Map()
async function rootOf(ctx, sessionID) {
  if (roots.has(sessionID)) return roots.get(sessionID)
  let root = sessionID
  try {
    for (let parent = root; parent; parent = (await ctx.session.get({ sessionID: root })).parentID) root = parent
  } catch {
    return sessionID // asked again at the next call
  }
  roots.set(sessionID, root)
  return root
}

// Before a call: say that this session is told here, so that Istaryo's
// replies leave what waits to the result's end. Istaryo's server is told only
// the calling session, so a subagent's leaves there whom it works for.
let calls = 0
async function stamp(ctx, sessionID) {
  if (!named(sessionID)) return
  const root = await rootOf(ctx, sessionID)
  try {
    if (root !== sessionID) writeFileSync(notices() + sessionID + ".root", root)
    writeFileSync(notices() + root + ".hook", "PostToolUse " + process.pid + "." + ++calls)
  } catch {}
}

// After a call: what waits for this session, once. Nothing waits under a
// subagent's id: the session it works for hears it after its own next call.
function waiting(sessionID) {
  if (!named(sessionID)) return
  const notice = notices() + sessionID + ".notice"
  const taken = notice + "." + process.pid + ".taken"
  try {
    readFileSync(notice)
    writeFileSync(notice + "-by", "PostToolUse")
    renameSync(notice, taken)
    const text = JSON.parse(readFileSync(taken, "utf8"))
    rmSync(taken, { force: true })
    return typeof text === "string" ? text : undefined
  } catch {}
}

export default {
  id: "imprint",
  // OpenCode 2: every plugin instance hears every session of the server, so
  // only the one in the session's own directory hands it over.
  async setup(ctx) {
    const ended = ["session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"]
    const controller = new AbortController()
    const follow = async () => {
      for await (const event of ctx.event.subscribe({ types: ended, signal: controller.signal })) {
        try {
          const sessionID = event.data.sessionID
          const { location } = await ctx.session.get({ sessionID })
          if (location.directory === ctx.location.directory) learn(sessionID, location.directory)
        } catch {}
      }
    }
    follow().catch(() => {})
    if (ctx.tool?.hook) {
      await ctx.tool.hook("execute.before", (event) => stamp(ctx, event.sessionID))
      await ctx.tool.hook("execute.after", (event) => {
        if (event.codemode || event.status !== "completed" || !event.result) return
        const text = waiting(event.sessionID)
        if (!text) return
        const content = event.result.content
        const shown = Array.isArray(content) ? content : content == null ? [] : [{ type: "text", text: String(content) }]
        event.result = { ...event.result, content: [...shown, { type: "text", text }] }
      })
    }
    return () => controller.abort()
  },
  // OpenCode 1.
  async server({ directory }) {
    return {
      event: async ({ event }) => {
        const props = event?.properties ?? {}
        const idle = event?.type === "session.idle" || (event?.type === "session.status" && props.status?.type === "idle")
        if (idle && typeof props.sessionID === "string") learn(props.sessionID, directory)
      },
    }
  },
}
`
}
