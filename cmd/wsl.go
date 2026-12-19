package cmd

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"time"
	"unicode/utf16"

	"github.com/hunter/imprint/internal/configfile"
	"github.com/hunter/imprint/internal/hooks"
	"github.com/hunter/imprint/internal/instructions"
	"github.com/hunter/imprint/internal/jsonutil"
	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/tomlutil"
	"github.com/pelletier/go-toml/v2"
)

// WSL registrations are explicit and never part of setup all's implicit scan.
// WSL itself chooses the distro's default user unless --user is supplied.
type wslProfile struct {
	Distribution   string `json:"distribution"`
	Home           string `json:"home"`
	ClaudeHome     string `json:"claude_home,omitempty"`
	ClaudeRegistry string `json:"claude_registry,omitempty"`
	CodexHome      string `json:"codex_home,omitempty"`
	CursorHome     string `json:"cursor_home,omitempty"`
	ClineHome      string `json:"cline_home,omitempty"`
	CopilotHome    string `json:"copilot_home,omitempty"`
	CursorCLI      string `json:"cursor_cli,omitempty"` // Cursor CLI as cursorLookup finds it (ADRs 0235, 0440)
	GrokHome       string `json:"grok_home,omitempty"`
	OpenCodeHome   string `json:"opencode_home,omitempty"` // OpenCode's configuration folder
	OpenCodeData   string `json:"opencode_data,omitempty"` // where it keeps its session database
}

// The clients a WSL profile can be registered for, and where each keeps its
// profile, are the clients table's wslHome entries (wslTargets, wslClientDir).

var runWSL = func(args ...string) (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	child := exec.CommandContext(ctx, "wsl.exe", args...)
	// Inno/Repair capture progress; discovery must not allocate a console.
	hideWSLConsole(child)
	var stderr strings.Builder
	child.Stderr = &stderr
	data, err := child.Output()
	if ctx.Err() != nil {
		return "", fmt.Errorf("WSL command timed out")
	}
	if err != nil {
		// wsl.exe reports its own failures (unknown distribution, WSL not
		// installed) on stdout; Linux commands report theirs on stderr.
		detail := strings.TrimSpace(stderr.String())
		if detail == "" {
			detail = strings.Join(strings.Fields(decodeWSL(data)), " ")
		}
		return "", fmt.Errorf("%w: %s", err, detail)
	}
	return decodeWSL(data), nil
}

func decodeWSL(data []byte) string {
	// Windows wsl --list emits UTF-16LE; commands inside Linux emit UTF-8.
	if len(data) >= 2 && (data[1] == 0 || (data[0] == 0xff && data[1] == 0xfe)) {
		units := make([]uint16, 0, len(data)/2)
		for i := 0; i+1 < len(data); i += 2 {
			units = append(units, uint16(data[i])|uint16(data[i+1])<<8)
		}
		return strings.TrimPrefix(string(utf16.Decode(units)), "\ufeff")
	}
	return string(data)
}

func validDistro(name string) bool {
	return name != "" && name != "." && name != ".." && !strings.ContainsAny(name, "\\/:|\r\n\x00")
}

func wslArgs(distro, user string, command ...string) []string {
	args := []string{"--distribution", distro}
	if user != "" {
		args = append(args, "--user", user)
	}
	return append(append(args, "--exec"), command...)
}

const wslProbe = `set -eu
home=${1:-$HOME}
claude=${2:-${CLAUDE_CONFIG_DIR:-$home/.claude}}
codex=${3:-${CODEX_HOME:-$home/.codex}}
printf '%s\n' "$home"
if [ -d "$claude" ]; then printf '%s\n' "$claude"; else printf '\n'; fi
if [ -d "$codex" ]; then printf '%s\n' "$codex"; else printf '\n'; fi
registry=$home/.claude.json
if [ -n "${2:-${CLAUDE_CONFIG_DIR:-}}" ]; then registry=$claude/.claude.json; fi
printf '%s\n' "$registry"
if [ -d "$home/.cursor" ]; then printf '%s\n' "$home/.cursor"; else printf '\n'; fi
cline=${CLINE_DIR:-$home/.cline}
if [ -d "$cline" ]; then printf '%s\n' "$cline"; else printf '\n'; fi
copilot=${COPILOT_HOME:-$home/.copilot}
if [ -d "$copilot" ]; then printf '%s\n' "$copilot"; else printf '\n'; fi
cli=$(HOME=$home sh -lc "$4" </dev/null 2>/dev/null | sed -n 's/^@own //p' | tail -n 1) || cli=
case "$cli" in /*) printf '%s\n' "$cli";; *) printf '\n';; esac
grok=${GROK_HOME:-$home/.grok}
if [ -d "$grok" ]; then printf '%s\n' "$grok"; else printf '\n'; fi
opencode=${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-$home/.config}/opencode}
data=${XDG_DATA_HOME:-$home/.local/share}/opencode
if [ -d "$opencode" ] || [ -d "$data" ] || [ -x "$home/.opencode/bin/opencode" ]; then
  printf '%s\n%s\n' "$opencode" "$data"
else printf '\n\n'; fi
`

// cursorLookup finds Cursor CLI in a distribution's login shell: cursor-agent,
// else agent, on its PATH, passing over another program that holds the name,
// else the newest version Cursor's installer keeps (ADR 0440). It is
// lookup_script(CURSOR) in imprint/dispatch/runners.py, with which the
// Dispatcher finds it there; tests/test_dispatch_clients.py compares the two.
const cursorLookup = `LC_ALL=C; export LC_ALL
said=; other=; seen=:
t=; command -v timeout >/dev/null 2>&1 && t='timeout 10'
own() {
  said=
  case $2 in */cursor-agent/versions/*) return 0;; esac
  said=$($t "$1" --version </dev/null 2>/dev/null | head -n 1)
  printf '%s\n' "$said" | grep -Eq '^[0-9]{4}\.[0-9]{2}\.[0-9]{2}-[0-9a-f]+$'
}
for name in cursor-agent agent; do
  found=$(command -v "$name") || continue
  case $found in /*) ;; *) continue;; esac
  real=$(readlink -f -- "$found") || real=$found
  case $seen in *":$real:"*) continue;; esac
  seen=$seen$real:
  if own "$found" "$real"; then printf '@own %s\n' "$found"; exit 0; fi
  [ -n "$other" ] || other=$(printf '%s\t%s\t%s' "$name" "$real" "$said")
done
newest=
for kept in "$HOME"/.local/share/cursor-agent/versions/*/cursor-agent; do
  if [ -f "$kept" ] && [ -x "$kept" ]; then newest=$kept; fi
done
if [ -n "$newest" ]; then printf '@own %s\n' "$newest"; exit 0; fi
if [ -n "$other" ]; then printf '@other\t%s\n' "$other"; fi
`

func probeWSL(distro, user, home, claude, codex string) (wslProfile, error) {
	if !validDistro(distro) {
		return wslProfile{}, fmt.Errorf("invalid WSL distribution")
	}
	value, err := runWSL(wslArgs(distro, user, "sh", "-c", wslProbe, "imprint-probe", home, claude, codex, cursorLookup)...)
	if err != nil {
		return wslProfile{}, err
	}
	lines := strings.Split(strings.ReplaceAll(value, "\r\n", "\n"), "\n")
	if len(lines) < 7 || !validLinuxPath(lines[0]) {
		return wslProfile{}, fmt.Errorf("invalid WSL profile response")
	}
	p := wslProfile{Distribution: distro, Home: lines[0], ClaudeHome: lines[1], CodexHome: lines[2], ClaudeRegistry: lines[3], CursorHome: lines[4],
		ClineHome: lines[5], CopilotHome: lines[6]}
	if len(lines) > 7 {
		p.CursorCLI = lines[7]
	}
	if len(lines) > 10 {
		p.GrokHome, p.OpenCodeHome, p.OpenCodeData = lines[8], lines[9], lines[10]
	}
	for _, dir := range []string{p.ClaudeHome, p.CodexHome, p.ClaudeRegistry, p.CursorHome, p.ClineHome, p.CopilotHome, p.CursorCLI, p.GrokHome, p.OpenCodeHome, p.OpenCodeData} {
		if dir != "" && !validLinuxPath(dir) {
			return wslProfile{}, fmt.Errorf("invalid WSL client path")
		}
	}
	return p, nil
}
func validLinuxPath(value string) bool {
	return strings.HasPrefix(value, "/") && !strings.ContainsAny(value, "\\\r\n\x00")
}

// wslListing is what `imprint wsl list` reports: each distribution's default
// user profile and, for every WSL target, the client's directory there and
// whether this installation enrolled it.
type wslListing struct {
	Targets       []wslTargetInfo   `json:"targets"`
	Distributions []wslDistribution `json:"distributions"`
	Error         string            `json:"error,omitempty"` // discovery itself failed
}

type wslTargetInfo struct {
	Name  string `json:"name"`
	Label string `json:"label"`
}

type wslDistribution struct {
	Distribution string      `json:"distribution"`
	Home         string      `json:"home,omitempty"`
	Error        string      `json:"error,omitempty"` // the profile probe failed
	Clients      []wslClient `json:"clients"`
}

type wslClient struct {
	Name     string `json:"name"`
	Profile  string `json:"profile"` // "" when the client has no profile there
	Enrolled bool   `json:"enrolled"`
}

// listWSL probes every distribution except Docker/Rancher utility ones, which
// can start a stopped distribution (ADR 0026). Enrollment is this
// installation's journal of default-user registrations plus the installer's
// saved selections; custom users and homes are managed from the CLI.
func listWSL(project string) wslListing {
	listing := wslListing{Targets: []wslTargetInfo{}, Distributions: []wslDistribution{}}
	for _, c := range clients {
		if c.wslHome != nil {
			listing.Targets = append(listing.Targets, wslTargetInfo{Name: c.name, Label: c.label})
		}
	}
	enrolled, err := enrolledWSL(project)
	if err != nil {
		listing.Error = err.Error()
		return listing
	}
	text, err := runWSL("--list", "--quiet")
	if err != nil {
		listing.Error = "WSL discovery unavailable: " + err.Error()
		return listing
	}
	for _, name := range strings.Split(text, "\n") {
		name = strings.TrimSpace(name)
		if !validDistro(name) || strings.HasPrefix(strings.ToLower(name), "docker-desktop") || strings.HasPrefix(strings.ToLower(name), "rancher-desktop") {
			continue
		}
		d := wslDistribution{Distribution: name, Clients: []wslClient{}}
		p, err := probeWSL(name, "", "", "", "")
		if err != nil {
			d.Error = err.Error()
		} else {
			d.Home = p.Home
		}
		for _, c := range clients {
			if c.wslHome == nil {
				continue
			}
			state := wslClient{Name: c.name, Enrolled: enrolled[name+"|"+c.name]}
			if err == nil {
				state.Profile = c.wslHome(p)
			}
			d.Clients = append(d.Clients, state)
		}
		listing.Distributions = append(listing.Distributions, d)
	}
	return listing
}

// enrolledWSL is the set of "distribution|target" default-user profiles this
// installation registered.
func enrolledWSL(project string) (map[string]bool, error) {
	records, err := readWSLRegistrations(project)
	if err != nil {
		return nil, err
	}
	enrolled := map[string]bool{}
	for _, r := range records {
		if r.User == "" && !r.CustomProfile {
			enrolled[r.Profile.Distribution+"|"+r.Target] = true
		}
	}
	selections, err := os.ReadFile(filepath.Join(project, ".wsl-integrations.txt"))
	if err != nil && !os.IsNotExist(err) {
		return nil, err
	}
	for _, line := range strings.Split(strings.TrimPrefix(string(selections), "\ufeff"), "\n") {
		if line = strings.TrimSpace(line); line != "" {
			enrolled[line] = true
		}
	}
	return enrolled, nil
}

func printWSLListing(listing wslListing) {
	if listing.Error != "" {
		output.Fail(listing.Error)
	}
	if len(listing.Distributions) == 0 {
		output.Info("No WSL distributions found.")
		return
	}
	labels := map[string]string{}
	for _, t := range listing.Targets {
		labels[t.Name] = t.Label
	}
	for _, d := range listing.Distributions {
		if d.Error != "" {
			fmt.Printf("  %s: %s\n", d.Distribution, d.Error)
			continue
		}
		fmt.Printf("  %s (%s)\n", d.Distribution, d.Home)
		for _, c := range d.Clients {
			state := "no profile"
			if c.Enrolled {
				state = "enrolled"
			} else if c.Profile != "" {
				state = "not enrolled"
			}
			fmt.Printf("    %-16s %-14s %s\n", labels[c.Name], state, c.Profile)
		}
	}
	fmt.Println()
	fmt.Println("  Enroll a profile with istaryo wsl setup --distribution NAME --target CLIENT; remove it with istaryo wsl remove.")
}

func shellQuote(s string) string { return "'" + strings.ReplaceAll(s, "'", "'\"'\"'") + "'" }
func wslUNC(distro, linuxPath string) string {
	return `\\wsl.localhost\` + distro + strings.ReplaceAll(path.Clean(linuxPath), "/", `\`)
}

func wslClaudeRegistry(p wslProfile) string {
	if p.ClaudeRegistry != "" {
		return p.ClaudeRegistry
	}
	if p.ClaudeHome != path.Join(p.Home, ".claude") {
		return path.Join(p.ClaudeHome, ".claude.json")
	}
	return path.Join(p.Home, ".claude.json")
}

// wslDriveMounts prints the distribution's Windows drive mounts from its
// kernel mount table, one "<drive path>\t<mount point>" line each: the table
// imprint.wsl_paths maps drive paths with (ADR 0026).
const wslDriveMounts = "while read -r source target kind rest; do\n" +
	"  case \"$source\" in [a-zA-Z]:*) case \"$kind\" in drvfs|9p) printf '%s\\t%s\\n' \"$source\" \"$target\";; esac;; esac\n" +
	"done < /proc/mounts"

// wslBridgeMarker opens every script imprint wsl setup writes, so setup may
// replace them and remove takes out only these.
const wslBridgeMarker = "# Imprint managed Windows runtime bridge"

// isIstaryoBridge reports whether content is the istaryo bridge this release
// writes (installWSLAlias): its first lines, not the marker anywhere, since
// every imprint binary carries the marker among its strings and a copy of one
// must not read as a bridge. Only this release writes istaryo bridges, so no
// older form needs matching; imprint bridges keep the looser test.
func isIstaryoBridge(content string) bool {
	return strings.HasPrefix(content, "#!/bin/sh\n"+wslBridgeMarker+" ("+CommandName+").\n")
}

// wslLauncher is the script, called name, that runs the Windows bridge with
// action before its own arguments: a client profile's imprint-wsl leaves the
// action to the client, the imprint command is the bridge's "cli".
func wslLauncher(p wslProfile, bp backendPaths, name string, action ...string) string {
	// wslpath honors custom Windows drive mount locations. No shell re-parses
	// client payloads: stdin goes directly to the stdlib Windows bridge.
	cli, _ := os.Executable()
	cli = canonicalBinary(cli)
	// OpenCode's registered data directory (may follow XDG_DATA_HOME) so the
	// idle learner opens the same store as istaryo learn (ADR 0447).
	opencodeData := ""
	if p.OpenCodeData != "" {
		opencodeData = " --opencode-data " + shellQuote(p.OpenCodeData)
	}
	return "#!/bin/sh\n" + wslBridgeMarker + " (" + name + ").\nset -eu\n" +
		"python=$(wslpath -u " + shellQuote(bp.VenvPython) + ")\n" +
		// Windows cannot enter a symlink through the distribution's UNC share.
		"cwd=$(pwd -P)\n" +
		"mounts=$(" + wslDriveMounts + ")\n" +
		// Claude Code's inbox, so the Windows server can relay the person's
		// messages to the session through this distribution (ADR 0245); and
		// how the session runs, so print mode keeps its permission prompts to
		// itself (ADR 0249); a Dispatched run's marker, so its hooks leave
		// its calls alone, and this process, whose ancestors hold Cursor's
		// command line (ADR 0277), and its parent, the client, which the
		// client's hooks find too (ADR 0475); and the workspace and client that Grok's
		// entry names (ADR 0446).
		"export WSLENV=\"${WSLENV:+$WSLENV:}CLAUDE_CODE_MESSAGING_SOCKET:CLAUDE_CODE_MESSAGING_TOKEN:CLAUDE_CODE_ENTRYPOINT:CLAUDE_CODE_SESSION_ATTENDED:IMPRINT_DISPATCH_RUN:IMPRINT_WORKSPACE:IMPRINT_CLIENT\"\n" +
		"exec \"$python\" " + shellQuote(wslBridge(bp.ProjectDir)) +
		" --cli " + shellQuote(cli) + " --data-dir " + shellQuote(bp.DataDir) + " --distribution " + shellQuote(p.Distribution) +
		" --cwd \"$cwd\" --mounts \"$mounts\" --client-session \"${CLAUDE_CODE_SESSION_ID:-${IMPRINT_CLIENT_SESSION:-}}\" --client-pid \"$$\" --client-parent \"$PPID\"" +
		" --home " + shellQuote(p.Home) + opencodeData + " " + strings.Join(append(action, `"$@"`), " ") + "\n"
}

func wslBridge(project string) string { return filepath.Join(project, "imprint", "wsl_bridge.py") }

// wslPromptScript is the notice hook of a client in a WSL profile (ADRs 0212,
// 0240, 0275, 0475): the Windows installation's shell script over the Windows
// data folder, where the conversation's Windows Imprint server writes,
// without Python. Its first argument is the hook event, UserPromptSubmit by
// default. The script names the client's process with its distribution, as
// the server does, since two distributions may each have a process 812.
func wslPromptScript(p wslProfile, bp backendPaths) string {
	return "#!/bin/sh\n" + wslBridgeMarker + " (imprint-prompt).\n" +
		"script=$(wslpath -u " + shellQuote(filepath.Join(bp.ProjectDir, "imprint", "prompt_notices.sh")) + ")\n" +
		"[ -f \"$script\" ] || exit 0 # an exit of 2 would refuse the call\n" +
		"exec sh \"$script\" \"$(wslpath -u " + shellQuote(bp.DataDir) + ")\" \"${1:-UserPromptSubmit}\" " + shellQuote(p.Distribution) + "\n"
}

// wslCommand is where a registration puts the command name, imprint or
// istaryo: the directory the Linux installer links them into (install.sh).
func wslCommand(p wslProfile, name string) string { return path.Join(p.Home, ".local", "bin", name) }

// wslCommandNames are the commands a registration writes into the home.
var wslCommandNames = []string{LegacyCommandName, CommandName}

// wslFile is what a path in a WSL home holds, as Windows reads it.
type wslFile struct {
	exists, regular bool
	content         string
}

func readWSLFile(file string) (wslFile, error) {
	// Lstat first: Windows reads a Linux symlink on \\wsl.localhost as missing.
	info, err := os.Lstat(file)
	if os.IsNotExist(err) {
		return wslFile{}, nil
	}
	if err != nil {
		return wslFile{}, err
	}
	if !info.Mode().IsRegular() {
		return wslFile{exists: true}, nil
	}
	content, err := os.ReadFile(file)
	if err != nil {
		return wslFile{}, err
	}
	return wslFile{exists: true, regular: true, content: string(content)}, nil
}

// installWSLCommand writes the imprint command into the profile's home. An
// imprint there that is not this command, such as the link of a Linux
// installation, keeps its place, and installWSLCommand reports false.
func installWSLCommand(p wslProfile, bp backendPaths, local func(string) string, makeExecutable func(string) error) (bool, error) {
	command := wslCommand(p, LegacyCommandName)
	previous, err := readWSLFile(local(command))
	if err != nil {
		return false, err
	}
	if previous.exists && !strings.Contains(previous.content, wslBridgeMarker) {
		return false, nil
	}
	if err := configfile.Write(local(command), []byte(wslLauncher(p, bp, LegacyCommandName, "cli"))); err != nil {
		return false, err
	}
	return true, makeExecutable(command)
}

// installWSLAlias makes istaryo in p's home follow the home's imprint command
// (ADR 0433). Beside an imprint that runs project's bridge, istaryo becomes
// that script under its own name, so it keeps the interpreter imprint's
// registration chose; an istaryo there that is not a bridge stays
// (aliasForeign). Beside any other imprint, such as a Linux installation's
// link, istaryo is that installation's to provide: this runtime's istaryo
// there leaves, and anything else stays. Without an imprint, istaryo stays.
func installWSLAlias(project string, p wslProfile, local func(string) string, makeExecutable func(string) error) (aliasLink, error) {
	legacy, err := readWSLFile(local(wslCommand(p, LegacyCommandName)))
	if err != nil {
		return aliasAbsent, err
	}
	command := wslCommand(p, CommandName)
	alias, err := readWSLFile(local(command))
	if err != nil {
		return aliasAbsent, err
	}
	runs := func(f wslFile) bool {
		return f.regular && strings.Contains(f.content, wslBridgeMarker) && strings.Contains(f.content, shellQuote(wslBridge(project)))
	}
	if !runs(legacy) {
		if legacy.exists && runs(alias) && isIstaryoBridge(alias.content) {
			return aliasAbsent, os.Remove(local(command))
		}
		return aliasAbsent, nil
	}
	if alias.exists && !isIstaryoBridge(alias.content) {
		return aliasForeign, nil
	}
	want := strings.Replace(legacy.content, wslBridgeMarker+" ("+LegacyCommandName+").", wslBridgeMarker+" ("+CommandName+").", 1)
	state := aliasPresent
	if alias.content != want {
		if err := configfile.Write(local(command), []byte(want)); err != nil {
			return aliasAbsent, err
		}
		state = aliasLinked
	}
	return state, makeExecutable(command)
}

// addWSLAliasCommands puts istaryo beside the imprint command of every WSL
// home this runtime registered (installWSLAlias). Windows setup runs it, so
// an update or repair brings istaryo to homes registered before it existed,
// from the CLI and the dashboard as well as from the installer's saved
// choices (ADR 0433). A home it cannot reach is reported and skipped.
func addWSLAliasCommands(project string) {
	records, err := readWSLRegistrations(project)
	if err != nil {
		output.Warn("Could not read the WSL registrations to add the " + CommandName + " command: " + err.Error())
		return
	}
	done := map[string]bool{}
	for _, r := range records {
		// The command belongs to the home, as in releaseWSLCommand.
		home := wslProfile{Distribution: r.Profile.Distribution, Home: r.Profile.Home}
		if done[home.Distribution+"\x00"+home.Home] {
			continue
		}
		done[home.Distribution+"\x00"+home.Home] = true
		command := wslCommand(home, CommandName)
		state, err := addWSLAliasCommand(project, home, r.User)
		switch {
		case err != nil:
			output.Warn(fmt.Sprintf("Could not add %s in WSL %s: %v", command, home.Distribution, err))
		case state == aliasLinked:
			output.Success(fmt.Sprintf("WSL %s runs this Istaryo as %s", home.Distribution, command))
		case state == aliasPresent:
			output.Skip(fmt.Sprintf("%s in WSL %s", command, home.Distribution))
		case state == aliasForeign:
			output.Warn(fmt.Sprintf("Left %s in WSL %s as it is: it is not Istaryo's WSL command", command, home.Distribution))
		}
	}
}

func addWSLAliasCommand(project string, home wslProfile, user string) (aliasLink, error) {
	if !validDistro(home.Distribution) || !validLinuxPath(home.Home) {
		return aliasAbsent, fmt.Errorf("invalid saved WSL profile")
	}
	local, err := wslProfileMapper(home, user)
	if err != nil {
		return aliasAbsent, err
	}
	files, err := openWSLFiles(home, user, "", local)
	if err != nil {
		return aliasAbsent, err
	}
	return installWSLAlias(project, home, files.path, func(value string) error {
		_, err := runWSL(wslArgs(home.Distribution, user, "chmod", "700", value)...)
		return err
	})
}

// releaseWSLCommand removes the commands from record's home before record is
// dropped, unless another recorded registration still uses that home; a
// command that runs another installation's bridge stays.
func releaseWSLCommand(project string, record wslRegistration, local func(string) string) error {
	records, err := readWSLRegistrations(project)
	if err != nil {
		return err
	}
	for _, r := range records {
		if r.Profile.Distribution == record.Profile.Distribution && r.Profile.Home == record.Profile.Home && !sameWSLRegistration(r, record) {
			return nil
		}
	}
	for _, name := range wslCommandNames {
		command := local(wslCommand(record.Profile, name))
		content, err := os.ReadFile(command)
		if os.IsNotExist(err) {
			continue
		}
		if err != nil {
			return err
		}
		if !strings.Contains(string(content), shellQuote(wslBridge(project))) {
			continue
		}
		if err := os.Remove(command); err != nil {
			return err
		}
	}
	return nil
}

func wslProfileMapper(p wslProfile, user string) (func(string) string, error) {
	type root struct{ linux, windows string }
	roots := []root{}
	for _, value := range []string{p.ClaudeHome, p.CodexHome, p.ClineHome, p.CopilotHome, p.GrokHome, p.OpenCodeHome, p.Home} {
		if value == "" {
			continue
		}
		converted, err := runWSL(wslArgs(p.Distribution, user, "wslpath", "-w", value)...)
		if err != nil {
			return nil, err
		}
		converted = strings.TrimSpace(converted)
		if !filepath.IsAbs(converted) {
			return nil, fmt.Errorf("WSL returned a nonabsolute Windows profile path")
		}
		roots = append(roots, root{path.Clean(value), converted})
	}
	return func(value string) string {
		best := -1
		for i, r := range roots {
			if (value == r.linux || strings.HasPrefix(value, r.linux+"/")) && (best < 0 || len(r.linux) > len(roots[best].linux)) {
				best = i
			}
		}
		if best >= 0 {
			r := roots[best]
			return filepath.Join(r.windows, filepath.FromSlash(strings.TrimPrefix(strings.TrimPrefix(value, r.linux), "/")))
		}
		return wslUNC(p.Distribution, value)
	}, nil
}

// wslHook is a lifecycle hook the bridge launcher answers.
type wslHook struct {
	event, matcher, action string
	timeout                int
	async                  bool
}

// wslLayout is what imprint wsl setup writes into a target's WSL profile and
// imprint wsl remove takes out again. A layout without a registry writes
// nothing. An idle layout's client does not run in the profile (Cursor
// without Cursor CLI, ADR 0235): setup writes nothing and the registration
// only lets learn read its store, while remove still takes out what an
// earlier setup wrote.
type wslLayout struct {
	registry, rootKey string // MCP server registry and its server table
	idle              bool
	toml              bool
	spec              map[string]any
	rules             string // instructions file
	rule              string // Imprint's text: the whole file when ownRules, else a managed block
	ownRules          bool
	formerRules       string // where setup wrote ownRules' file before; removed
	grokRules         bool   // rules is Grok's: a managed block, kept only while Claude Code's does not reach Grok (ADR 0446)
	listedRules       bool   // rules is listed in the registry's "instructions" (OpenCode)
	hooks             string // Claude-style hooks file; "" for a client without hooks
	cursorHooks       bool   // hooks is Cursor's hooks.json: {version, hooks: {event: [{command, matcher}]}}
	hookSet           []wslHook
	owned             string // a hooks or plugin file Istaryo writes whole (Copilot, Grok, OpenCode)
	ownedContent      []byte
	permission        bool      // Claude Code's permission for Imprint's tools
	prompt            string    // the notice hooks' script (Claude Code, Codex, Cursor, Grok); "" for other clients
	promptHooks       []wslHook // the notice hooks in hooks; action is the event the script is told, "" for a prompt
}

// The scripts a registration writes into the client's folder.
const (
	wslLauncherName = "imprint-wsl"
	wslPromptName   = "imprint-prompt"
)

// files are the files setup writes for the client whose folder is dir.
func (l wslLayout) files(dir string) []string {
	if l.registry == "" {
		return nil
	}
	return slices.DeleteFunc([]string{path.Join(dir, wslLauncherName), l.registry, l.rules, l.hooks, l.owned, l.prompt},
		func(file string) bool { return file == "" })
}

// wslLayoutOf is target's layout in the client folder dir. data is the
// runtime's data folder, which OpenCode's plugin names; a caller that only
// reads or removes the files has no use for it.
func wslLayoutOf(p wslProfile, target, dir, data string) wslLayout {
	launcher := path.Join(dir, wslLauncherName)
	hook := func(action string) string { return shellQuote(launcher) + " hook " + action }
	stdio := map[string]any{"command": launcher, "args": []any{"mcp"}, "env": map[string]any{}}
	lifecycle := []wslHook{{"SessionStart", "startup|resume", "session-start", 10, false}, {"Stop", "", "stop", 120, true}}
	// On each prompt, and after each tool call, so a working agent hears a comment mid-turn (ADR 0240).
	notices := []wslHook{{"UserPromptSubmit", "", "", 5, false}, {"PostToolUse", "", "PostToolUse", 5, false}}
	switch target {
	case "claude-code":
		// Claude's user-scoped MCP registry is beside its config directory by
		// default; CLAUDE_CONFIG_DIR moves the registry into that directory.
		return wslLayout{registry: wslClaudeRegistry(p), rootKey: "mcpServers", spec: stdio,
			rules: path.Join(dir, "CLAUDE.md"), rule: instructions.ClaudeCodeCLAUDE,
			hooks: path.Join(dir, "settings.json"), permission: true, prompt: path.Join(dir, wslPromptName),
			// After a failed tool call too, which Claude Code reports apart (ADR 0475).
			promptHooks: append(notices, wslHook{"PostToolUseFailure", "", "PostToolUseFailure", 5, false}), hookSet: append(lifecycle,
				wslHook{"PreCompact", "", "pre-compact", 90, false},
				wslHook{"PostToolUse", "mcp__imprint__search", "post-search", 10, true},
				wslHook{"PreToolUse", "Read|Grep|Glob", "pre-read", 10, false},
				wslHook{"PermissionRequest", "", "permission-request", hooks.PermissionRequestTimeout, false})}
	case "codex":
		// Codex's notice hooks run the same script as Claude Code's (ADR 0275).
		// env_vars forwards Dispatched session pins through Codex's short MCP
		// allowlist, as the native Codex registration does (T-y91xj). Its
		// approval requests reach the Windows dashboard through the launcher
		// before Codex asks (ADR 0515).
		codex := map[string]any{"command": launcher, "args": []any{"mcp"}, "env": map[string]any{},
			"env_vars": []any{"IMPRINT_WORKSPACE", "IMPRINT_DISPATCH_RUN", "IMPRINT_DISPATCH_DEADLINE"}}
		return wslLayout{registry: path.Join(dir, "config.toml"), rootKey: "mcp_servers", toml: true, spec: codex,
			rules: path.Join(dir, "AGENTS.md"), rule: instructions.CodexRule, hooks: path.Join(dir, "hooks.json"),
			prompt: path.Join(dir, wslPromptName), promptHooks: notices, hookSet: append(lifecycle,
				wslHook{"PermissionRequest", "", "codex-permission-request", hooks.CodexPermissionRequestTimeout, false})}
	case "copilot":
		// The Copilot home's MCP servers, instructions and hooks (ADR 0057).
		return wslLayout{registry: path.Join(dir, "mcp-config.json"), rootKey: "mcpServers",
			spec:  copilotServer(launcher, []any{"mcp"}, map[string]any{}),
			rules: path.Join(dir, "copilot-instructions.md"), rule: instructions.CopilotRule,
			owned: path.Join(dir, "hooks", "imprint.json"), ownedContent: copilotHooks(hook("copilot-session-start"), hook("stop"))}
	case "cursor":
		// Cursor CLI runs inside the distribution and reads the profile's
		// MCP servers, user rules and hooks; the Windows app's agent is wired
		// by Imprint's Windows Cursor setup (ADRs 0052, 0235). Its hooks are
		// the ones Windows Cursor gets, through the launcher (ADR 0236). Its
		// entry forwards the session's IMPRINT_* variables as the native one
		// does (ADR 0264).
		cursor := map[string]any{"command": launcher, "args": []any{"mcp"}, "env": cursorSessionEnv()}
		return wslLayout{registry: path.Join(dir, "mcp.json"), rootKey: "mcpServers", spec: cursor, idle: p.CursorCLI == "",
			rules: path.Join(dir, "rules", "imprint", "imprint.mdc"), rule: instructions.CursorRule, ownRules: true,
			formerRules: path.Join(dir, "rules", "imprint.mdc"), // before ADR 0446
			prompt:      path.Join(dir, wslPromptName), promptHooks: cursorNoticeHooks,
			hooks: path.Join(dir, "hooks.json"), cursorHooks: true, hookSet: []wslHook{
				{"sessionStart", "", "session-start", 0, false},
				{"preCompact", "", "pre-compact", 0, false},
				{"postToolUse", "MCP:search", "post-search", 0, false},
				{"postToolUse", "Read|Grep", "cursor-post-read", 0, false},
				{"stop", "", "stop", 0, false},
				{"sessionEnd", "", "stop", 0, false},
				// A call Cursor will ask about waits briefly for the dashboard's Deny (ADR 0277).
				{"beforeShellExecution", "", "cursor-approval", hooks.CursorApprovalTimeout, false},
				{"beforeMCPExecution", "", "cursor-approval", hooks.CursorApprovalTimeout, false}}}
	case "cline":
		// Cline's data and rules under its directory; its hooks receive no
		// transcript, so it gets none (ADR 0056).
		return wslLayout{registry: path.Join(dir, "data", "settings", "cline_mcp_settings.json"), rootKey: "mcpServers",
			spec:  clineServer(launcher, []any{"mcp"}, map[string]any{}),
			rules: path.Join(dir, "rules", "imprint.md"), rule: instructions.ClineRule, ownRules: true}
	case "grok":
		// Grok's own files, as the native registration writes them (ADR
		// 0446). Claude Code's launcher is another path, so Grok runs both
		// clients' hooks and the hook lets the first one act.
		return wslLayout{registry: path.Join(dir, "config.toml"), rootKey: "mcp_servers", toml: true,
			spec:  grokServer(launcher, []any{"mcp"}, grokSessionEnv()),
			rules: path.Join(dir, "rules", "imprint.md"), rule: instructions.GrokRule, grokRules: true,
			prompt: path.Join(dir, wslPromptName),
			owned:  path.Join(dir, "hooks", "imprint.json"), ownedContent: grokHooksFile(append([]hookSpec{
				{"SessionStart", "", hook("session-start"), 10, false},
				{"Stop", "", hook("stop"), 120, false},
				{"PostToolUse", "mcp__imprint__search", hook("post-search"), 10, false},
				{"PreToolUse", "Read|Grep|Glob", hook("pre-read"), 10, false}},
				grokNoticeHooks(func(event string) string { return shellQuote(path.Join(dir, wslPromptName)) + " " + event })...))}
	case "opencode":
		// The native registration's entry, listed rules and plugin, with the
		// launcher in place of the interpreter (ADRs 0124, 0447).
		return wslLayout{registry: path.Join(dir, "opencode.json"), rootKey: "mcp",
			spec:  openCodeServer([]any{launcher, "mcp"}, map[string]any{}),
			rules: path.Join(dir, "imprint.md"), rule: instructions.OpenCodeRule, ownRules: true, listedRules: true,
			owned: path.Join(dir, "plugins", "imprint.js"), ownedContent: []byte(openCodePlugin(data, launcher, "hook", "opencode-idle"))}
	}
	return wslLayout{}
}

// applyWSLProfile takes a filesystem mapper so fixtures never use real homes.
func applyWSLProfile(p wslProfile, bp backendPaths, target string, local func(string) string, makeExecutable func(string) error) error {
	dir, err := wslClientDir(p, target)
	if err != nil {
		return err
	}
	if dir == "" {
		return fmt.Errorf("%s profile not detected in %s", target, p.Distribution)
	}
	layout := wslLayoutOf(p, target, dir, bp.DataDir)
	if layout.registry == "" || layout.idle {
		return nil
	}
	launcher := path.Join(dir, wslLauncherName)
	if previous, err := os.ReadFile(local(launcher)); err == nil && !strings.Contains(string(previous), wslBridgeMarker) {
		return fmt.Errorf("refusing to overwrite an unrecognized launcher: %s", launcher)
	} else if err != nil && !os.IsNotExist(err) {
		return err
	}
	if err := configfile.Write(local(launcher), []byte(wslLauncher(p, bp, wslLauncherName))); err != nil {
		return err
	}
	if err := makeExecutable(launcher); err != nil {
		return err
	}
	if layout.toml {
		_, err = tomlutil.EnsureMCPServer(local(layout.registry), "imprint", layout.spec)
	} else {
		_, err = jsonutil.EnsureMCPServerAtKey(local(layout.registry), layout.rootKey, "imprint", layout.spec)
	}
	if err != nil {
		return err
	}
	if rule := rulesFor(target, bp.DataDir); rule != "" {
		layout.rule = rule
	}
	if layout.permission {
		if _, err := jsonutil.EnsurePermission(local(layout.hooks), "mcp__imprint__*"); err != nil {
			return err
		}
	}
	if layout.grokRules {
		if _, err := wslGrokRules(p, layout, local).settle(layout.rule); err != nil {
			return err
		}
	} else if layout.ownRules {
		if err := configfile.Write(local(layout.rules), []byte(layout.rule)); err != nil {
			return err
		}
		if layout.formerRules != "" {
			if err := retireFormerCursorRule(local(layout.formerRules)); err != nil {
				return err
			}
		}
		if layout.listedRules {
			if _, err := ensureOpenCodeInstruction(local(layout.registry), layout.rules); err != nil {
				return err
			}
		}
	} else {
		existing, err := os.ReadFile(local(layout.rules))
		if err != nil && !os.IsNotExist(err) {
			return err
		}
		managed := instructions.MarkerStart + "\n" + layout.rule + instructions.MarkerEnd + "\n"
		if err := configfile.Write(local(layout.rules), []byte(instructions.MergeManaged(string(existing), managed))); err != nil {
			return err
		}
	}
	setHook := func(h wslHook, command string) error {
		if layout.cursorHooks {
			return jsonutil.SetOwnedCursorHook(local(layout.hooks), h.event, h.matcher, command, h.timeout)
		}
		return jsonutil.SetOwnedHookWithMatcher(local(layout.hooks), h.event, h.matcher, command, h.timeout, h.async)
	}
	for _, h := range layout.hookSet {
		if err := setHook(h, shellQuote(launcher)+" hook "+h.action); err != nil {
			return err
		}
	}
	if layout.prompt != "" {
		if previous, err := os.ReadFile(local(layout.prompt)); err == nil && !strings.Contains(string(previous), wslBridgeMarker) {
			return fmt.Errorf("refusing to overwrite an unrecognized script: %s", layout.prompt)
		}
		if err := configfile.Write(local(layout.prompt), []byte(wslPromptScript(p, bp))); err != nil {
			return err
		}
		if err := makeExecutable(layout.prompt); err != nil {
			return err
		}
		for _, h := range layout.promptHooks {
			if err := setHook(h, strings.TrimSpace(shellQuote(layout.prompt)+" "+h.action)); err != nil {
				return err
			}
		}
	}
	if layout.owned != "" {
		if err := configfile.Write(local(layout.owned), layout.ownedContent); err != nil {
			return err
		}
	}
	return nil
}

// wslGrokRules are the files that decide which rules reach Grok in a profile.
func wslGrokRules(p wslProfile, layout wslLayout, local func(string) string) grokRules {
	return grokRules{rule: local(layout.rules), claude: local(wslClaudeRules(p)), config: local(layout.registry)}
}

// wslClaudeRules are the Claude Code instructions Grok loads too.
func wslClaudeRules(p wslProfile) string { return path.Join(p.Home, ".claude", "CLAUDE.md") }

// settleWSLGrokRules brings the rules of a Grok this installation registered
// in p's home in line after another client there was set up or removed, as
// settleNativeGrokRules does on this computer.
func settleWSLGrokRules(project string, p wslProfile, local func(string) string) error {
	records, err := readWSLRegistrations(project)
	if err != nil {
		return err
	}
	for _, r := range records {
		if r.Target != "grok" || r.Profile.Distribution != p.Distribution || r.Profile.Home != p.Home || r.Profile.GrokHome == "" {
			continue
		}
		files, err := openWSLFiles(r.Profile, r.User, "grok", local)
		if err != nil {
			return err
		}
		launcher, err := os.ReadFile(files.path(path.Join(r.Profile.GrokHome, wslLauncherName)))
		if err != nil || !strings.Contains(string(launcher), shellQuote(wslBridge(project))) {
			continue // not written yet, or another installation's
		}
		// The change was to another client, which does not fail for Grok's links.
		if err := files.refused(); err != nil {
			output.Warn("Grok's rules stay as they are: " + err.Error())
			continue
		}
		layout := wslLayoutOf(r.Profile, "grok", r.Profile.GrokHome, "")
		_, err = wslGrokRules(r.Profile, layout, files.path).settle(rulesFor("grok", platform.DataDir(project)))
		if err := errors.Join(err, files.restoreModes()); err != nil {
			return err
		}
	}
	return nil
}

// runsLauncher reports whether an MCP entry starts launcher: its command, or
// the first word of OpenCode's, which is a list.
func runsLauncher(entry map[string]any, launcher string) bool {
	if words, ok := entry["command"].([]any); ok {
		return len(words) > 0 && words[0] == launcher
	}
	return entry["command"] == launcher
}

func removeWSLProfile(p wslProfile, target string, local func(string) string) error {
	dir, err := wslClientDir(p, target)
	if err != nil {
		return err
	}
	if dir == "" {
		return fmt.Errorf("client profile was not found")
	}
	layout := wslLayoutOf(p, target, dir, "")
	if layout.registry == "" {
		return nil
	}
	launcher := path.Join(dir, wslLauncherName)
	previous, err := os.ReadFile(local(launcher))
	if err != nil && !os.IsNotExist(err) {
		return err
	}
	written := err == nil
	if written && !strings.Contains(string(previous), wslBridgeMarker) {
		return fmt.Errorf("unrecognized launcher; refusing removal")
	}
	var data map[string]any
	if layout.toml {
		content, readErr := os.ReadFile(local(layout.registry))
		if readErr != nil && !os.IsNotExist(readErr) {
			return readErr
		}
		if err := toml.Unmarshal(content, &data); err != nil {
			return err
		}
	} else {
		data, err = jsonutil.ReadJSON(local(layout.registry))
		if err != nil && !os.IsNotExist(err) {
			return err
		}
	}
	if servers, ok := data[layout.rootKey].(map[string]any); ok {
		if entry, ok := servers["imprint"].(map[string]any); ok && !runsLauncher(entry, launcher) {
			if !written {
				// No launcher, so this registration wrote nothing here (Cursor
				// without Cursor CLI): another runtime's files stay as they are.
				return nil
			}
			return fmt.Errorf("imprint now points to another runtime; refusing to remove it")
		}
	}
	if layout.toml {
		_, err = tomlutil.RemoveMCPServer(local(layout.registry), "imprint")
	} else {
		_, err = jsonutil.RemoveMCPServer(local(layout.registry), layout.rootKey, "imprint")
	}
	if err != nil {
		return err
	}
	if layout.hooks != "" {
		owned := []string{shellQuote(launcher) + " hook "}
		if layout.prompt != "" {
			owned = append(owned, shellQuote(layout.prompt))
		}
		if _, err := jsonutil.RemoveHooksMatching(local(layout.hooks), owned); err != nil && !os.IsNotExist(err) {
			return err
		}
	}
	if layout.prompt != "" {
		if content, err := os.ReadFile(local(layout.prompt)); err == nil && strings.Contains(string(content), wslBridgeMarker) {
			if err := os.Remove(local(layout.prompt)); err != nil {
				return err
			}
		} else if err != nil && !os.IsNotExist(err) {
			return err
		}
	}
	if layout.owned != "" {
		if err := os.Remove(local(layout.owned)); err != nil && !os.IsNotExist(err) {
			return err
		}
	}
	if layout.listedRules {
		if err := removeOpenCodeInstruction(local(layout.registry), layout.rules); err != nil {
			return err
		}
	}
	if layout.ownRules {
		for _, rules := range []string{layout.rules, layout.formerRules} {
			if rules == "" {
				continue
			}
			content, err := os.ReadFile(local(rules))
			if err != nil && !os.IsNotExist(err) {
				return err
			}
			// The full rule, or the short one setup writes for a client that loads skills (ADR 0214).
			if err == nil && (string(content) == layout.rule || string(content) == instructions.Rule(target, false)) {
				if err := os.Remove(local(rules)); err != nil {
					return err
				}
				removeRuleFolder(local(rules))
			}
		}
	} else if layout.grokRules {
		if err := removeRuleFile(local(layout.rules)); err != nil {
			return err
		}
	} else if content, err := os.ReadFile(local(layout.rules)); err == nil {
		if strings.Contains(string(content), instructions.MarkerStart) {
			if err := configfile.Write(local(layout.rules), []byte(instructions.MergeManaged(string(content), ""))); err != nil {
				return err
			}
		}
	} else if !os.IsNotExist(err) {
		return err
	}
	if layout.permission {
		if err := removePermission(local(layout.hooks), "mcp__imprint__*"); err != nil {
			return err
		}
	}
	if err := os.Remove(local(launcher)); err != nil && !os.IsNotExist(err) {
		return err
	}
	return nil
}

// wslClineSessions is where Cline keeps sessions in a WSL profile: the
// default place under its directory, since the profile's environment
// overrides are not read (ADR 0026).
func wslClineSessions(p wslProfile) string {
	if p.ClineHome == "" {
		return ""
	}
	return path.Join(p.ClineHome, "data", "sessions")
}

func WSL(args []string) {
	if runtime.GOOS != "windows" {
		output.Fail("Run istaryo wsl from the Windows installation")
	}
	if len(args) == 0 {
		output.Fail("Usage: istaryo wsl list [--json] | setup|remove --distribution NAME --target " + WSLTargets())
	}
	flags := flag.NewFlagSet("wsl", flag.ContinueOnError)
	distro := flags.String("distribution", "", "WSL distribution")
	user := flags.String("user", "", "WSL Linux user (default: distro default)")
	target := flags.String("target", "", wslTargetChoices())
	home := flags.String("home", "", "Explicit Linux home (disposable profiles or nondefault configuration)")
	claude := flags.String("claude-home", "", "Explicit CLAUDE_CONFIG_DIR")
	codex := flags.String("codex-home", "", "Explicit CODEX_HOME")
	python := flags.String("python", "", "Explicit Windows Istaryo interpreter (default: installed venv)")
	installerFile := flags.String("installer-file", "", "Write installer discovery rows to this file")
	asJSON := flags.Bool("json", false, "Print the listing as JSON (what the dashboard reads)")
	if err := flags.Parse(args[1:]); err != nil {
		output.Fail(err.Error())
	}
	if flags.NArg() != 0 {
		output.Fail("Unexpected WSL arguments")
	}
	switch args[0] {
	case "list":
		listing := listWSL(platform.FindProjectDir())
		switch {
		case *installerFile != "":
			if listing.Error != "" {
				fmt.Fprintln(os.Stderr, listing.Error)
			}
			var rows strings.Builder
			for _, d := range listing.Distributions {
				if d.Error != "" {
					fmt.Fprintf(os.Stderr, "Skipping WSL distribution %s: %s\n", d.Distribution, d.Error)
				}
				for _, c := range d.Clients {
					if c.Profile != "" {
						fmt.Fprintf(&rows, "%s|%s\n", d.Distribution, c.Name)
					}
				}
			}
			if err := os.WriteFile(*installerFile, []byte(rows.String()), 0600); err != nil {
				output.Fail(err.Error())
			}
		case *asJSON:
			_ = json.NewEncoder(os.Stdout).Encode(listing)
		default:
			printWSLListing(listing)
		}
	case "setup", "remove":
		if !slices.Contains(wslTargets(), *target) {
			output.Fail("target must be " + wslTargetChoices())
		}
		p, err := probeWSL(*distro, *user, *home, *claude, *codex)
		if err != nil {
			output.Fail(err.Error())
		}
		project := platform.FindProjectDir()
		local, err := wslProfileMapper(p, *user)
		if err != nil {
			output.Fail(err.Error())
		}
		record := wslRegistration{Profile: p, User: *user, Target: *target, CustomProfile: *home != "" || *claude != "" || *codex != ""}
		if args[0] == "remove" {
			if err := unregisterWSLClient(project, record, local, false); err != nil {
				output.Fail(err.Error())
			}
			// Only default-user registrations are represented in installer choices.
			if *user == "" && *home == "" && *claude == "" && *codex == "" {
				selectionFile := filepath.Join(project, ".wsl-integrations.txt")
				if content, err := os.ReadFile(selectionFile); err == nil {
					kept := []string{}
					for _, line := range strings.Split(strings.TrimSpace(strings.TrimPrefix(string(content), "\ufeff")), "\n") {
						if strings.TrimSpace(line) != p.Distribution+"|"+*target {
							kept = append(kept, line)
						}
					}
					if err := configfile.Write(selectionFile, []byte(strings.Join(kept, "\n")+"\n")); err != nil {
						output.Fail(err.Error())
					}
				} else if !os.IsNotExist(err) {
					output.Fail(err.Error())
				}
			}
			// Imprint's skills and personas leave that profile's folders (ADR 0301).
			applySkills(platform.VenvPython(project), project, platform.DataDir(project))
			output.Success("Removed the selected WSL bridge; memories and other integrations are preserved")
			return
		}
		bp := backendPaths{ProjectDir: project, VenvPython: platform.VenvPython(project), DataDir: platform.DataDir(project)}
		if *python != "" {
			bp.VenvPython = *python
		}
		if !platform.FileExists(bp.VenvPython) {
			output.Fail("Windows runtime missing; run istaryo bootstrap first")
		}
		chmod := func(value string) error {
			_, err := runWSL(wslArgs(p.Distribution, *user, "chmod", "700", value)...)
			return err
		}
		err = registerWSLClient(project, record, bp, local, func(value string) error {
			err := chmod(value)
			if err == nil {
				_, err = runWSL(wslArgs(p.Distribution, *user, value, "probe")...)
			}
			return err
		})
		if err != nil {
			output.Fail("WSL registration failed: " + err.Error())
		}
		files, err := openWSLFiles(p, *user, "", local)
		if err != nil {
			output.Fail("WSL registration failed: " + err.Error())
		}
		installed, err := installWSLCommand(p, bp, files.path, chmod)
		if err != nil {
			output.Fail("WSL registration failed: " + err.Error())
		}
		aliased, err := installWSLAlias(project, p, files.path, chmod)
		if err != nil {
			output.Fail("WSL registration failed: " + err.Error())
		}
		// The user's skills and personas reach the profile's folders now (ADR 0301).
		applySkills(bp.VenvPython, project, bp.DataDir)
		if installed {
			output.Info(fmt.Sprintf("WSL %s runs this Istaryo as %s", p.Distribution, wslCommand(p, LegacyCommandName)))
		} else {
			output.Warn(fmt.Sprintf("Left %s in WSL %s as it is: it is not Istaryo's WSL command (a Linux installation's link, for one), so %s there is not this Istaryo's either",
				wslCommand(p, LegacyCommandName), p.Distribution, CommandName))
		}
		switch aliased {
		case aliasLinked, aliasPresent:
			output.Info(fmt.Sprintf("WSL %s runs this Istaryo as %s", p.Distribution, wslCommand(p, CommandName)))
		case aliasForeign:
			output.Warn(fmt.Sprintf("Left %s in WSL %s as it is: it is not Istaryo's WSL command", wslCommand(p, CommandName), p.Distribution))
		}
		if *target == "cursor" && p.CursorCLI == "" {
			output.Success(fmt.Sprintf("Registered Cursor's conversations in WSL %s for istaryo learn. No Cursor CLI there; the Cursor app's MCP server and hooks come from Istaryo's Windows Cursor setup.", p.Distribution))
			return
		}
		next := "Restart the client and review/trust its hooks."
		dir, _ := wslClientDir(p, *target)
		if layout := wslLayoutOf(p, *target, dir, ""); layout.hooks == "" && layout.owned == "" || *target == "grok" || *target == "opencode" {
			next = "Restart the client." // Grok and OpenCode ask for no trust in the user's own hooks and plugins
		}
		if *target == "cursor" {
			next = "Start a new Cursor CLI session and approve the imprint server when it asks; Cursor's conversations there are learned too."
		}
		output.Success(fmt.Sprintf("Registered Istaryo for %s in WSL %s. %s", *target, p.Distribution, next))
	default:
		output.Fail("Unknown WSL command: " + args[0])
	}
}
