package platform

import (
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"sync"
)

type PythonCandidate struct {
	Cmd       string
	ExtraArgs []string // prepended to every invocation, e.g. ["-3"] for Windows py launcher
}

func OSName() string {
	switch runtime.GOOS {
	case "darwin":
		return "macos"
	default:
		return runtime.GOOS
	}
}

// ── WSL2 detection + path translation ──────────────────────────

// isWSLOverride is test-only. nil means "use the real detector".
var isWSLOverride *bool

var (
	isWSLOnce   sync.Once
	isWSLCached bool
)

// IsWSL reports whether we're running inside a WSL1/WSL2 guest. Cached after
// the first call. Detection mirrors what imprint/api.py uses: a "microsoft"
// or "wsl" substring in /proc/version (case-insensitive).
func IsWSL() bool {
	if isWSLOverride != nil {
		return *isWSLOverride
	}
	isWSLOnce.Do(func() {
		if runtime.GOOS != "linux" {
			return
		}
		data, err := os.ReadFile("/proc/version")
		if err != nil {
			return
		}
		s := strings.ToLower(string(data))
		isWSLCached = strings.Contains(s, "microsoft") || strings.Contains(s, "wsl")
	})
	return isWSLCached
}

var (
	// Drive-letter paths: `C:\...` or `C:/...`
	winDriveRe = regexp.MustCompile(`^([A-Za-z]):[\\/](.*)$`)
	// WSL UNC paths pasted from Windows Explorer: `\\wsl$\Distro\rest` or
	// `\\wsl.localhost\Distro\rest`. We strip the prefix and distro name
	// since we're already inside the distro.
	wslUNCRe = regexp.MustCompile(`^\\\\wsl(?:\$|\.localhost)\\[^\\]+\\(.*)$`)
)

// TranslateWSLPath converts a Windows-style absolute path to its WSL mount
// equivalent when running inside WSL. Returns the input unchanged on non-WSL
// hosts or when the input isn't a Windows path.
//
// Examples (WSL only):
//
//	C:\Users\alex       → /mnt/c/Users/alex
//	c:/Users/alex       → /mnt/c/Users/alex
//	\\wsl$\Ubuntu\home  → /home
//	/home/alex          → /home/alex   (unchanged)
//	relative/thing      → relative/thing   (unchanged)
func TranslateWSLPath(p string) string {
	if p == "" || !IsWSL() {
		return p
	}
	if m := winDriveRe.FindStringSubmatch(p); m != nil {
		drive := strings.ToLower(m[1])
		rest := strings.ReplaceAll(m[2], `\`, "/")
		return "/mnt/" + drive + "/" + rest
	}
	if m := wslUNCRe.FindStringSubmatch(p); m != nil {
		rest := strings.ReplaceAll(m[1], `\`, "/")
		return "/" + rest
	}
	return p
}

func PythonCandidates() []PythonCandidate {
	if runtime.GOOS == "windows" {
		return []PythonCandidate{
			{Cmd: "py", ExtraArgs: []string{"-3"}},
			{Cmd: "python3.13"},
			{Cmd: "python3.12"},
			{Cmd: "python3.11"},
			{Cmd: "python3.10"},
			{Cmd: "python3"},
			{Cmd: "python"},
		}
	}

	var candidates []PythonCandidate

	// On macOS, check Homebrew versioned formula paths first.
	// `brew install python@3.X` puts the binary at /opt/homebrew/bin/python3.X
	// (Apple Silicon) or /usr/local/bin/python3.X (Intel), and also under
	// the opt prefix. Check both so we find them even when not on PATH.
	if runtime.GOOS == "darwin" {
		for _, prefix := range []string{"/opt/homebrew", "/usr/local"} {
			// Compatible versions first (highest preferred).
			for _, minor := range []string{"13", "12", "11", "10"} {
				candidates = append(candidates, PythonCandidate{
					Cmd: filepath.Join(prefix, "bin", "python3."+minor),
				})
				candidates = append(candidates, PythonCandidate{
					Cmd: filepath.Join(prefix, "opt", "python@3."+minor, "bin", "python3."+minor),
				})
			}
			// Potentially too-new versions — won't be selected, but detected
			// so the error message can tell the user what was found.
			for _, minor := range []string{"14", "15", "16"} {
				candidates = append(candidates, PythonCandidate{
					Cmd: filepath.Join(prefix, "bin", "python3."+minor),
				})
			}
		}
	}

	// Standard PATH-based candidates, highest compatible version first.
	candidates = append(candidates,
		PythonCandidate{Cmd: "python3.13"},
		PythonCandidate{Cmd: "python3.12"},
		PythonCandidate{Cmd: "python3.11"},
		PythonCandidate{Cmd: "python3.10"},
		PythonCandidate{Cmd: "python3"},
		PythonCandidate{Cmd: "python"},
	)

	return candidates
}

// IsAppBundle reports whether the given project directory is inside a macOS
// .app bundle, where the filesystem is read-only after installation.
func IsAppBundle(projectDir string) bool {
	return runtime.GOOS == "darwin" && strings.Contains(projectDir, ".app/Contents/")
}

// MutableBaseDir returns the writable base directory for mutable state
// (venv, data). When projectDir is inside a read-only .app bundle, returns
// ~/.local/share/imprint; otherwise returns projectDir itself.
func MutableBaseDir(projectDir string) string {
	if IsAppBundle(projectDir) {
		return filepath.Join(HomeDir(), ".local", "share", "imprint")
	}
	return projectDir
}

// VenvDir returns the path to the Python virtual environment directory,
// redirecting to a writable location when inside an app bundle.
func VenvDir(projectDir string) string {
	return filepath.Join(MutableBaseDir(projectDir), ".venv")
}

func VenvPython(projectDir string) string {
	if runtime.GOOS == "windows" && os.Getenv("IMPRINT_WSL_DISTRO") != "" {
		if python := os.Getenv("IMPRINT_WSL_PYTHON"); python != "" {
			return python
		}
	}
	return VenvBin(projectDir, "python")
}

func VenvBin(projectDir, name string) string {
	base := MutableBaseDir(projectDir)
	if runtime.GOOS == "windows" {
		return filepath.Join(base, ".venv", "Scripts", name+".exe")
	}
	return filepath.Join(base, ".venv", "bin", name)
}

// UvBinary returns the path to the bundled `uv` executable shipped in the
// install tree. uv is a static Rust binary (from Astral) that replaces host
// Python + pip as the install-time dependency: it downloads its own Python
// via python-build-standalone and installs wheels into the venv.
//
// Release packaging drops the platform-specific binary at
// `<projectDir>/bin/uv[.exe]` (see scripts/fetch-uv.{sh,ps1} and the
// `fetch-uv` Makefile target).
func UvBinary(projectDir string) string {
	name := "uv"
	if runtime.GOOS == "windows" {
		name = "uv.exe"
	}
	return filepath.Join(projectDir, "bin", name)
}

// ProfileStatePath returns the path to the JSON file that records the
// active install profile (cpu|gpu|auto: llama.cpp's build). Written by
// `imprint bootstrap` / `imprint profile set`, read by `imprint setup` when
// no explicit flags are passed so subsequent runs stay consistent.
func ProfileStatePath(projectDir string) string {
	return filepath.Join(DataDir(projectDir), "profile.json")
}

// UvPythonInstallDir returns the directory where uv will extract the
// python-build-standalone interpreter. Scoped to the imprint install tree
// (or its writable mirror when the install is inside a read-only .app
// bundle) so Imprint's Python stays isolated from any other uv user on the
// machine and uninstalling Imprint removes Python too.
//
// Passed as UV_PYTHON_INSTALL_DIR when invoking uv.
func UvPythonInstallDir(projectDir string) string {
	return filepath.Join(MutableBaseDir(projectDir), "python")
}

// UvCacheDir returns the wheel cache dir for uv. Scoped alongside the
// Python install so Imprint's cache is self-contained and the user can
// clear it without affecting other Python tooling.
func UvCacheDir(projectDir string) string {
	return filepath.Join(MutableBaseDir(projectDir), ".uv-cache")
}

func HomeDir() string {
	home, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	return home
}

func ClaudeSettingsPath() string {
	return filepath.Join(HomeDir(), ".claude", "settings.json")
}

// ClaudeConfigDir is Claude Code's profile directory: CLAUDE_CONFIG_DIR, as
// Claude Code reads it, else ~/.claude.
func ClaudeConfigDir() string {
	if dir := os.Getenv("CLAUDE_CONFIG_DIR"); dir != "" {
		return dir
	}
	return filepath.Join(HomeDir(), ".claude")
}

// CursorConfigDir returns the user-global Cursor config directory (~/.cursor).
func CursorConfigDir() string {
	return filepath.Join(HomeDir(), ".cursor")
}

// CursorMCPPath returns the user-global Cursor MCP servers config file.
func CursorMCPPath() string {
	return filepath.Join(CursorConfigDir(), "mcp.json")
}

// CursorRulesDir returns the user-global Cursor rules directory.
// Cursor reads rules from ~/.cursor/rules/*.mdc.
func CursorRulesDir() string {
	return filepath.Join(CursorConfigDir(), "rules")
}

// CursorRulePath is Istaryo's Cursor rule. It sits in a folder of its own
// because Cursor reads rules in subfolders and Grok, which also loads
// ~/.cursor/rules, reads only the top level (ADR 0446).
func CursorRulePath() string { return filepath.Join(CursorRulesDir(), "imprint", "imprint.mdc") }

// CursorFormerRulePath is where that rule was before ADR 0446.
func CursorFormerRulePath() string { return filepath.Join(CursorRulesDir(), "imprint.mdc") }

// GrokHome is Grok's directory, on every platform: GROK_HOME, default ~/.grok.
func GrokHome() string {
	if dir := os.Getenv("GROK_HOME"); dir != "" {
		return dir
	}
	return filepath.Join(HomeDir(), ".grok")
}

// GrokConfigPath is Grok's user configuration, which holds its MCP servers.
func GrokConfigPath() string { return filepath.Join(GrokHome(), "config.toml") }

// GrokRulePath is Istaryo's rules file. Grok loads every *.md directly in
// its rules folder into each session.
func GrokRulePath() string { return filepath.Join(GrokHome(), "rules", "imprint.md") }

// GrokHooksPath is Istaryo's hooks file. Grok reads every *.json in its
// hooks folder.
func GrokHooksPath() string { return filepath.Join(GrokHome(), "hooks", "imprint.json") }

// CodexConfigPath returns the user-global Codex CLI config (~/.codex/config.toml).
func CodexConfigPath() string {
	return filepath.Join(CodexHome(), "config.toml")
}

// CodexHome honors the host's configured profile directory.
func CodexHome() string {
	if dir := os.Getenv("CODEX_HOME"); dir != "" {
		return dir
	}
	return filepath.Join(HomeDir(), ".codex")
}

// VSCodeUserDirs are VS Code's stable and Insiders user-profile directories.
func VSCodeUserDirs() []string {
	home := HomeDir()
	var roots []string
	switch runtime.GOOS {
	case "darwin":
		base := filepath.Join(home, "Library", "Application Support")
		roots = []string{
			filepath.Join(base, "Code", "User"),
			filepath.Join(base, "Code - Insiders", "User"),
		}
	case "windows":
		appData := os.Getenv("APPDATA")
		if appData == "" {
			appData = filepath.Join(home, "AppData", "Roaming")
		}
		roots = []string{
			filepath.Join(appData, "Code", "User"),
			filepath.Join(appData, "Code - Insiders", "User"),
		}
	default:
		base := filepath.Join(home, ".config")
		roots = []string{
			filepath.Join(base, "Code", "User"),
			filepath.Join(base, "Code - Insiders", "User"),
		}
	}
	return roots
}

// CopilotHome is COPILOT_HOME, else ~/.copilot: GitHub Copilot's home, which
// VS Code's Copilot harness, the Copilot CLI and JetBrains share for MCP
// servers, instructions, hooks and sessions.
func CopilotHome() string {
	if dir := os.Getenv("COPILOT_HOME"); dir != "" {
		return dir
	}
	return filepath.Join(HomeDir(), ".copilot")
}

// Cline's directories, resolved as Cline 4 (every surface: the VS Code
// extension and its forks, the CLI, JetBrains and the desktop app) resolves
// them: an environment override, else its place under the one before. Cline
// trims each value and treats an empty one as unset.
func clineEnv(name, fallback string) string {
	if value := strings.TrimSpace(os.Getenv(name)); value != "" {
		return value
	}
	return fallback
}

// ClineDir is CLINE_DIR, else ~/.cline: Cline's rules, hooks and data root.
func ClineDir() string { return clineEnv("CLINE_DIR", filepath.Join(HomeDir(), ".cline")) }

// ClineDataDir is CLINE_DATA_DIR, else <ClineDir>/data.
func ClineDataDir() string { return clineEnv("CLINE_DATA_DIR", filepath.Join(ClineDir(), "data")) }

// ClineSessionsDir is CLINE_SESSION_DATA_DIR, else <ClineDataDir>/sessions:
// one folder per session, which imprint learn reads.
func ClineSessionsDir() string {
	return clineEnv("CLINE_SESSION_DATA_DIR", filepath.Join(ClineDataDir(), "sessions"))
}

// ClineMCPSettingsPath is CLINE_MCP_SETTINGS_PATH, else
// <ClineDataDir>/settings/cline_mcp_settings.json.
func ClineMCPSettingsPath() string {
	return clineEnv("CLINE_MCP_SETTINGS_PATH", filepath.Join(ClineDataDir(), "settings", "cline_mcp_settings.json"))
}

// CursorHooksPath returns the user-global Cursor hooks config (~/.cursor/hooks.json).
func CursorHooksPath() string {
	return filepath.Join(CursorConfigDir(), "hooks.json")
}

// CodexHooksPath returns the user-global Codex hooks config (~/.codex/hooks.json).
func CodexHooksPath() string {
	return filepath.Join(CodexHome(), "hooks.json")
}

// CodexAgentsPath returns the user-global Codex AGENTS.md (~/.codex/AGENTS.md).
func CodexAgentsPath() string {
	return filepath.Join(CodexHome(), "AGENTS.md")
}

// ── Windows-side user profile (WSL-aware) ──────────────────────

var (
	winUserOnce    sync.Once
	winUserProfile string
)

// WindowsUserProfile returns the Windows “%USERPROFILE%“ as a WSL-mount
// path (e.g. “/mnt/c/Users/alex“) when running inside WSL. Returns the
// empty string on non-WSL hosts or when the Windows user can't be resolved.
// Cached after the first call.
//
// Resolution order:
//  1. “cmd.exe /C echo %USERPROFILE%“ — authoritative, reads the real
//     Windows env.
//  2. Scan “/mnt/c/Users/“ and pick the only non-system entry (falls
//     back when cmd.exe is absent from PATH, e.g. in some locked-down
//     WSL configs).
func WindowsUserProfile() string {
	if !IsWSL() {
		return ""
	}
	winUserOnce.Do(func() {
		if p := resolveFromCmdExe(); p != "" {
			winUserProfile = p
			return
		}
		winUserProfile = resolveFromUsersDir()
	})
	return winUserProfile
}

func resolveFromCmdExe() string {
	cmd := exec.Command("cmd.exe", "/C", "echo", "%USERPROFILE%")
	out, err := cmd.Output()
	if err != nil {
		return ""
	}
	raw := strings.TrimSpace(string(out))
	if raw == "" || raw == "%USERPROFILE%" {
		return ""
	}
	translated := TranslateWSLPath(raw)
	if translated == "" || translated == raw {
		// Translation didn't produce a /mnt/... path — bail.
		return ""
	}
	if _, err := os.Stat(translated); err != nil {
		return ""
	}
	return translated
}

// resolveFromUsersDir scans /mnt/c/Users for the single non-system profile
// directory. Works for typical single-user Windows installs without needing
// cmd.exe on PATH.
func resolveFromUsersDir() string {
	base := "/mnt/c/Users"
	entries, err := os.ReadDir(base)
	if err != nil {
		return ""
	}
	systemDirs := map[string]struct{}{
		"Public": {}, "Default": {}, "Default User": {}, "All Users": {},
		"WDAGUtilityAccount": {}, "desktop.ini": {},
	}
	var found string
	for _, e := range entries {
		name := e.Name()
		if strings.HasPrefix(name, ".") {
			continue
		}
		if _, skip := systemDirs[name]; skip {
			continue
		}
		if !e.IsDir() {
			continue
		}
		if found != "" {
			// Multiple profiles — ambiguous, caller should specify.
			return ""
		}
		found = filepath.Join(base, name)
	}
	return found
}

// ── Desktop app MCP config paths ───────────────────────────────

// ClaudeDesktopConfigPath returns the path where Imprint should write
// Anthropic's Claude Desktop MCP config. WSL-aware and Microsoft-Store-
// install aware.
//
// Windows (including WSL) has three layouts, newest first:
//
//  1. **Claude-Data** — current builds keep all their data, the config
//     included, in “%LOCALAPPDATA%\Claude-Data\<install>\claude_desktop_config.json“
//     (“<install>“ is the package family in lower case for the Store
//     package, e.g. “claude_pzs8sxrjxfjjc“). Its README says older files
//     may be left under %APPDATA%\Claude, which these builds no longer read.
//  2. **Microsoft Store** (MSIX) before Claude-Data — the “%APPDATA%“
//     virtualisation redirects the config under
//     “%LOCALAPPDATA%\Packages\Claude_<publisherHash>\LocalCache\Roaming\Claude\claude_desktop_config.json“.
//     The publisher hash varies per vendor, so we glob “Packages/Claude_*“.
//  3. **Standalone installer** — config at “%APPDATA%\Claude\claude_desktop_config.json“.
//
// Resolution order: the first candidate whose directory already exists
// (the app has run there), else the first candidate (create-on-write).
//
// Returns the empty string if the platform is unsupported or (on WSL) the
// Windows profile can't be resolved.
func ClaudeDesktopConfigPath() string {
	candidates := claudeDesktopConfigCandidates()
	if len(candidates) == 0 {
		return ""
	}
	// Prefer a candidate whose parent directory already exists (app has run
	// at least once), so Store installs win over the standalone fallback
	// when both virtually exist.
	for _, c := range candidates {
		if DirExists(filepath.Dir(c)) {
			return c
		}
	}
	// None of the config dirs exist yet — return the first candidate so
	// the writer can create it.
	return candidates[0]
}

// ClaudeDesktopConfigPaths returns all supported layouts, including standalone
// and Store installs, so an uninstall also cleans a previously selected layout.
// Only ClaudeDesktopConfigPath is the one the app reads.
func ClaudeDesktopConfigPaths() []string { return claudeDesktopConfigCandidates() }

// claudeDesktopConfigCandidates returns every candidate config path for the
// current host, ordered by preference (Store install before standalone).
func claudeDesktopConfigCandidates() []string {
	var winProfile string
	isWin := runtime.GOOS == "windows"
	if IsWSL() {
		winProfile = WindowsUserProfile()
		if winProfile == "" {
			return nil
		}
	} else if isWin {
		winProfile = HomeDir()
	}

	if winProfile != "" {
		return claudeDesktopWindowsCandidates(winProfile)
	}

	switch runtime.GOOS {
	case "darwin":
		return []string{
			filepath.Join(HomeDir(), "Library", "Application Support", "Claude", "claude_desktop_config.json"),
		}
	case "linux":
		xdg := os.Getenv("XDG_CONFIG_HOME")
		if xdg == "" {
			xdg = filepath.Join(HomeDir(), ".config")
		}
		return []string{filepath.Join(xdg, "Claude", "claude_desktop_config.json")}
	}
	return nil
}

// claudeDesktopWindowsCandidates lists the Windows layouts under one user
// profile, newest first (see ClaudeDesktopConfigPath).
func claudeDesktopWindowsCandidates(winProfile string) []string {
	local := filepath.Join(winProfile, "AppData", "Local")
	var out []string
	// Claude-Data: one directory per install; README.txt sits beside them.
	installs, _ := filepath.Glob(filepath.Join(local, "Claude-Data", "*"))
	for _, dir := range installs {
		if DirExists(dir) {
			out = append(out, filepath.Join(dir, "claude_desktop_config.json"))
		}
	}
	// Store install before Claude-Data: %LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude
	matches, _ := filepath.Glob(filepath.Join(local, "Packages", "Claude_*", "LocalCache", "Roaming", "Claude"))
	for _, m := range matches {
		out = append(out, filepath.Join(m, "claude_desktop_config.json"))
	}
	// Standalone: %APPDATA%\Claude (always appended as fallback).
	return append(out, filepath.Join(winProfile, "AppData", "Roaming", "Claude", "claude_desktop_config.json"))
}

// ClaudeDesktopInstallMarker returns a path whose existence proves Claude
// Desktop is installed on this host. Used by SetupClaudeDesktop for the
// "is the app present?" check — the config file itself is created lazily
// (first MCP edit), so we can't use it as a presence signal.
//
// Windows/WSL: uses the same candidate list as ClaudeDesktopConfigPath
// and returns the first existing parent dir.
func ClaudeDesktopInstallMarker() string {
	if runtime.GOOS == "darwin" && !IsWSL() {
		return "/Applications/Claude.app"
	}
	for _, c := range claudeDesktopConfigCandidates() {
		if DirExists(filepath.Dir(c)) {
			return filepath.Dir(c)
		}
	}
	// Secondary Windows signals: Local/Claude (browser extension native host)
	// or a Packages/Claude_* dir even without the LocalCache/Roaming path
	// yet (e.g. app installed but never launched).
	var winProfile string
	if IsWSL() {
		winProfile = WindowsUserProfile()
	} else if runtime.GOOS == "windows" {
		winProfile = HomeDir()
	}
	if winProfile != "" {
		for _, p := range []string{
			filepath.Join(winProfile, "AppData", "Local", "Claude"),
		} {
			if DirExists(p) {
				return p
			}
		}
		matches, _ := filepath.Glob(filepath.Join(winProfile, "AppData", "Local", "Packages", "Claude_*"))
		if len(matches) > 0 {
			return matches[0]
		}
	}
	return ""
}

// ChatGPTDesktopInstallMarker returns a path that exists only when the
// OpenAI ChatGPT Desktop app is installed. WSL-aware (checks the Windows
// side of the mount). Used for detection only — ChatGPT Desktop does not
// ship a local MCP config file; MCP connectors are wired in-app via
// Settings → Connectors with a hosted (SSE) server, not a local stdio
// server like Imprint. Returns the empty string on unsupported platforms.
func ChatGPTDesktopInstallMarker() string {
	if IsWSL() {
		profile := WindowsUserProfile()
		if profile == "" {
			return ""
		}
		return chatGPTDesktopIn(filepath.Join(profile, "AppData", "Local"))
	}
	switch runtime.GOOS {
	case "darwin":
		return "/Applications/ChatGPT.app"
	case "windows":
		local := os.Getenv("LOCALAPPDATA")
		if local == "" {
			local = filepath.Join(HomeDir(), "AppData", "Local")
		}
		return chatGPTDesktopIn(local)
	}
	return ""
}

// chatGPTDesktopIn is ChatGPT Desktop's folder under a Windows profile's
// AppData\Local: the installer's Programs\OpenAI\ChatGPT, else the package
// folder of the Microsoft Store (MSIX) app, Packages\OpenAI.ChatGPT-Desktop_*.
// With neither, the installer's path, which then does not exist.
func chatGPTDesktopIn(local string) string {
	installed := filepath.Join(local, "Programs", "OpenAI", "ChatGPT")
	if DirExists(installed) {
		return installed
	}
	if matches, _ := filepath.Glob(filepath.Join(local, "Packages", "OpenAI.ChatGPT-Desktop_*")); len(matches) > 0 {
		return matches[0]
	}
	return installed
}

// OpenClawConfigDir returns the user-global OpenClaw config directory (~/.openclaw).
func OpenClawConfigDir() string {
	return filepath.Join(HomeDir(), ".openclaw")
}

// OpenClawMCPPath returns the user-global OpenClaw config file. MCP server
// registrations live under the nested `mcp.servers` key in this file.
func OpenClawMCPPath() string {
	return filepath.Join(OpenClawConfigDir(), "openclaw.json")
}

// OpenCode's directories, resolved as OpenCode resolves them on every
// platform: XDG base directories under the home, and OPENCODE_CONFIG_DIR for
// its configuration directory (ADR 0124).
func openCodeXDG(name string, fallback ...string) string {
	if dir := os.Getenv(name); dir != "" {
		return filepath.Join(dir, "opencode")
	}
	return filepath.Join(append([]string{HomeDir()}, append(fallback, "opencode")...)...)
}

// OpenCodeConfigDir is OPENCODE_CONFIG_DIR, else $XDG_CONFIG_HOME/opencode,
// default ~/.config/opencode.
func OpenCodeConfigDir() string {
	if dir := os.Getenv("OPENCODE_CONFIG_DIR"); dir != "" {
		return dir
	}
	return openCodeXDG("XDG_CONFIG_HOME", ".config")
}

// OpenCodeDataDir is $XDG_DATA_HOME/opencode, default ~/.local/share/opencode:
// the session databases imprint learn reads.
func OpenCodeDataDir() string { return openCodeXDG("XDG_DATA_HOME", ".local", "share") }

// OpenCodeConfigPath is OpenCode's global opencode.json, where Imprint's MCP
// server and instructions file are registered.
func OpenCodeConfigPath() string { return filepath.Join(OpenCodeConfigDir(), "opencode.json") }

// OpenCodeRulePath is Imprint's instructions file, listed in the config's
// "instructions" so it adds to the user's AGENTS.md instead of replacing the
// ~/.claude/CLAUDE.md fallback OpenCode reads without one.
func OpenCodeRulePath() string { return filepath.Join(OpenCodeConfigDir(), "imprint.md") }

// OpenCodePluginPath is Imprint's plugin, which learns a session when it goes idle.
func OpenCodePluginPath() string { return filepath.Join(OpenCodeConfigDir(), "plugins", "imprint.js") }

// ClineRulesPath is Imprint's global Cline rule, <ClineDir>/rules/imprint.md.
// Cline reads every file in its global rules directories as an always-on rule.
func ClineRulesPath() string {
	return filepath.Join(ClineDir(), "rules", "imprint.md")
}

// ── Skill and persona folders (ADR 0169) ──────────────────────
//
// Where each client reads user-level skills (Agent Skills: a folder per skill
// with a SKILL.md), as each client's documentation lists them on 2026-11-09,
// the client's preferred folder first. ~/.agents/skills is the shared one:
// Codex, Cursor, Copilot, OpenCode and Grok all read it; Claude Code reads
// only its own.

// AgentsSkillsDir is the shared user-level skills folder, ~/.agents/skills.
func AgentsSkillsDir() string { return filepath.Join(HomeDir(), ".agents", "skills") }

// ClaudeSkillsDir is Claude Code's personal skills folder.
func ClaudeSkillsDir() string { return filepath.Join(ClaudeConfigDir(), "skills") }

// ClaudeAgentsDir is Claude Code's user-level subagents folder, where
// personas are written as <name>.md.
func ClaudeAgentsDir() string { return filepath.Join(ClaudeConfigDir(), "agents") }

// CursorAgentsDirs: Cursor reads user-level subagents (Markdown with YAML
// front matter) from ~/.cursor/agents and, for compatibility, Claude Code's
// ~/.claude/agents (ADR 0171). It also lists ~/.codex/agents, which holds
// Codex's TOML files; Imprint does not count on Cursor reading those.
func CursorAgentsDirs() []string {
	return []string{filepath.Join(CursorConfigDir(), "agents"), filepath.Join(HomeDir(), ".claude", "agents")}
}

// CodexAgentsDir is where Codex reads personal custom agents, one TOML file
// each (ADR 0171): ~/.codex/agents, under CODEX_HOME when that is set.
func CodexAgentsDir() string { return filepath.Join(CodexHome(), "agents") }

// CursorSkillsDirs: Cursor reads ~/.agents/skills and ~/.cursor/skills, and
// for compatibility ~/.claude/skills and ~/.codex/skills. The fewest-folders
// plan still uses this list for coverage; ~/.cursor/skills is also a required
// target wherever Cursor is connected, because not every surface or setting
// reads the others (ADR 0300).
func CursorSkillsDirs() []string {
	home := HomeDir()
	return []string{AgentsSkillsDir(), filepath.Join(CursorConfigDir(), "skills"),
		filepath.Join(home, ".claude", "skills"), filepath.Join(home, ".codex", "skills")}
}

// CopilotSkillsDirs: Copilot's personal skills, ~/.agents/skills or its home's.
func CopilotSkillsDirs() []string {
	return []string{AgentsSkillsDir(), filepath.Join(CopilotHome(), "skills")}
}

// GrokSkillsDirs: Grok reads ~/.agents/skills and its own skills folder. It
// also reads Claude Code's and Cursor's, which the person can switch off in
// Grok's settings, so Istaryo doesn't count on them.
func GrokSkillsDirs() []string {
	return []string{AgentsSkillsDir(), filepath.Join(GrokHome(), "skills")}
}

// OpenCodeSkillsDirs: OpenCode reads its config folder's skills and, for
// compatibility, ~/.agents/skills and ~/.claude/skills.
func OpenCodeSkillsDirs() []string {
	return []string{AgentsSkillsDir(), filepath.Join(OpenCodeConfigDir(), "skills"),
		filepath.Join(HomeDir(), ".claude", "skills")}
}

// DataDir returns the data directory for imprint storage, redirecting to a
// writable location when the project dir is inside a read-only app bundle.
func DataDir(projectDir string) string {
	if override := os.Getenv("IMPRINT_DATA_DIR"); override != "" {
		return override
	}
	return filepath.Join(MutableBaseDir(projectDir), "data")
}

// DesktopProfileDir is the desktop shell's Electron profile: window positions
// and the dashboard's browser storage. Electron keeps it under the per-user
// directory os.UserConfigDir returns, named after ui-electron/package.json,
// so every installation's shell shares it. Empty when that directory is
// unknown.
func DesktopProfileDir() string {
	dir, err := os.UserConfigDir()
	if err != nil {
		return ""
	}
	return filepath.Join(dir, "imprint-ui")
}

// DetectShell returns the shell name and the path to its RC file.
// On Windows, it returns "powershell" and the PowerShell profile path.
func DetectShell() (name string, rcFile string) {
	if runtime.GOOS == "windows" {
		home := HomeDir()
		// PowerShell 7+ (pwsh) uses Documents\PowerShell\; Windows PowerShell
		// 5.1 (the inbox version) uses Documents\WindowsPowerShell\. Prefer
		// PS7 when pwsh.exe is on PATH, fall back to 5.1 otherwise.
		ps7Profile := filepath.Join(home, "Documents", "PowerShell", "Microsoft.PowerShell_profile.ps1")
		ps5Profile := filepath.Join(home, "Documents", "WindowsPowerShell", "Microsoft.PowerShell_profile.ps1")
		if _, err := exec.LookPath("pwsh"); err == nil {
			return "powershell", ps7Profile
		}
		return "powershell", ps5Profile
	}

	shell := os.Getenv("SHELL")
	shellName := filepath.Base(shell)
	home := HomeDir()

	switch shellName {
	case "zsh":
		return "zsh", filepath.Join(home, ".zshrc")
	case "bash":
		if runtime.GOOS == "darwin" {
			bashrc := filepath.Join(home, ".bashrc")
			if _, err := os.Stat(bashrc); os.IsNotExist(err) {
				return "bash", filepath.Join(home, ".bash_profile")
			}
		}
		return "bash", filepath.Join(home, ".bashrc")
	case "fish":
		return "fish", filepath.Join(home, ".config", "fish", "config.fish")
	default:
		return shellName, ""
	}
}

// AliasLine returns the appropriate alias definition for the given shell and alias name.
func AliasLine(shellName, name, targetPath string) string {
	switch shellName {
	case "powershell":
		return `function ` + name + ` { & "` + targetPath + `" @args }`
	case "fish":
		return `alias ` + name + ` "` + targetPath + `"`
	default:
		return `alias ` + name + `="` + targetPath + `"`
	}
}

// AliasSearchPattern returns the string to grep for when checking if an alias already exists.
func AliasSearchPattern(shellName, name string) string {
	if shellName == "powershell" {
		return "function " + name
	}
	return "alias " + name
}

// ReplaceAliasBlock replaces an existing alias line for the given name.
// Looks for the "# <name> CLI alias" marker first (comment + next line).
// Falls back to finding the bare alias/function line directly.
func ReplaceAliasBlock(content, name, newAliasLine string) string {
	marker := "# " + name + " CLI alias"
	idx := strings.Index(content, marker)
	if idx >= 0 {
		// Marker found — replace the line after it
		afterMarker := idx + len(marker)
		if afterMarker < len(content) && content[afterMarker] == '\n' {
			afterMarker++
		}
		endOfAlias := strings.Index(content[afterMarker:], "\n")
		if endOfAlias < 0 {
			endOfAlias = len(content) - afterMarker
		}
		end := afterMarker + endOfAlias
		return content[:afterMarker] + newAliasLine + content[end:]
	}

	// No marker — find the bare alias line
	for _, prefix := range []string{
		`alias ` + name + `=`,
		`alias ` + name + ` `,
		`function ` + name,
	} {
		idx = strings.Index(content, prefix)
		if idx >= 0 {
			endOfLine := strings.Index(content[idx:], "\n")
			if endOfLine < 0 {
				endOfLine = len(content) - idx
			}
			end := idx + endOfLine
			return content[:idx] + newAliasLine + content[end:]
		}
	}

	return content
}

func PythonInstallHint() string {
	switch runtime.GOOS {
	case "linux":
		return "sudo apt install python3.13 (or: sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt install python3.13)"
	case "darwin":
		return "brew install python@3.13"
	case "windows":
		return "download Python 3.13 from https://www.python.org/downloads/"
	default:
		return "install Python 3.12–3.13"
	}
}

// linuxDistroID reads /etc/os-release and returns the ID= value (e.g.
// "ubuntu", "fedora", "arch"). Returns "" when the file is missing or
// unparseable — callers should treat that as "unknown distro".
func linuxDistroID() string {
	data, err := os.ReadFile("/etc/os-release")
	if err != nil {
		return ""
	}
	for _, line := range strings.Split(string(data), "\n") {
		if v, ok := strings.CutPrefix(line, "ID="); ok {
			return strings.ToLower(strings.Trim(v, `"`))
		}
	}
	return ""
}

func PipInstallHint() string {
	switch runtime.GOOS {
	case "linux":
		return "sudo apt install python3-pip"
	case "darwin":
		return "python3 -m ensurepip --upgrade"
	case "windows":
		return "python -m ensurepip --upgrade"
	default:
		return "install pip"
	}
}

// projectRootMarkers are files whose presence indicates the imprint project root.
var projectRootMarkers = []string{"go.mod", "requirements.txt", "imprint/__main__.py"}

// FindProjectDir walks up from the binary's directory to find the project root
// (identified by having go.mod, requirements.txt, or imprint/__main__.py).
// If the walk-up fails, checks the standard install location (~/.local/share/imprint).
// Falls back to the binary's directory.
func FindProjectDir() string {
	exe, err := os.Executable()
	if err != nil {
		wd, _ := os.Getwd()
		return wd
	}
	exe, err = filepath.EvalSymlinks(exe)
	if err != nil {
		wd, _ := os.Getwd()
		return wd
	}

	dir := filepath.Dir(exe)
	// Walk up looking for project root markers.
	if found := walkUpForRoot(dir); found != "" {
		return found
	}

	// Fallback: check standard install location.
	installDir := filepath.Join(HomeDir(), ".local", "share", "imprint")
	if hasProjectMarker(installDir) {
		return installDir
	}

	return dir
}

// walkUpForRoot walks up from dir looking for a project root marker.
func walkUpForRoot(dir string) string {
	current := dir
	for {
		if hasProjectMarker(current) {
			return current
		}
		parent := filepath.Dir(current)
		if parent == current {
			break
		}
		current = parent
	}
	return ""
}

// hasProjectMarker returns true if any project root marker exists in dir.
func hasProjectMarker(dir string) bool {
	for _, marker := range projectRootMarkers {
		if _, err := os.Stat(filepath.Join(dir, marker)); err == nil {
			return true
		}
	}
	return false
}

// FileContains checks if a file exists and contains the given substring.
func FileContains(path, substr string) bool {
	data, err := os.ReadFile(path)
	if err != nil {
		return false
	}
	return strings.Contains(string(data), substr)
}

// FileExists returns true if the path exists.
func FileExists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

// DirExists returns true if the path exists and is a directory.
func DirExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.IsDir()
}
