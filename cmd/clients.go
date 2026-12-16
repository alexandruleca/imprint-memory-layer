package cmd

import (
	"encoding/json"
	"fmt"
	"slices"
	"strings"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
)

// clientTarget is the optional client argument of connect and disconnect.
func clientTarget(command string, args []string) string {
	if len(args) > 1 {
		output.Fail("Usage: " + CommandName + " " + command + " [" + ClientTargets() + "]")
	}
	if len(args) == 1 {
		return args[0]
	}
	return "all"
}

// Connect registers the installed runtime with the target's clients (default
// all): MCP server, hooks and instructions, as setup writes them. Unlike
// enable it installs and starts nothing, so the dashboard can run it while it
// runs from that runtime.
func Connect(args []string) {
	target := clientTarget("connect", args)
	if !connectClients(target, installedBackend) {
		output.Fail("unknown client: " + target + " (expected: " + ClientTargets() + ")")
	}
}

// Disconnect removes this runtime from the target's clients (default all): its
// MCP registrations, hooks, Claude permission and managed instructions, in
// local profiles and in the WSL profiles recorded for those clients. Unlike
// disable it stops nothing, so the dashboard can run it.
func Disconnect(args []string) {
	target := clientTarget("disconnect", args)
	selected, ok := selectClients(target)
	if !ok {
		output.Fail("unknown client: " + target + " (expected: " + ClientTargets() + ")")
	}
	if err := disconnectClients(selected, platform.FindProjectDir()); err != nil {
		output.Fail("Cleanup incomplete; run istaryo disconnect again after fixing it: " + err.Error())
	}
	names := "every client"
	if target != "all" {
		names = selected[0].label
	}
	output.Success("Disconnected Istaryo from " + names + ". Run istaryo connect to reconnect.")
}

// clientStatus is one line of `imprint clients`.
type clientStatus struct {
	Name      string `json:"name"`
	Label     string `json:"label"`
	Connected bool   `json:"connected"`
	Error     string `json:"error,omitempty"`
	// Skills are the folders the client reads skills from, preferred first,
	// Personas the folders it reads personas from, preferred first, and
	// PersonaFormat how they hold one there ("codex": TOML; ADRs 0169, 0171).
	Skills        []string `json:"skills,omitempty"`
	Personas      []string `json:"personas,omitempty"`
	PersonaFormat string   `json:"persona_format,omitempty"`
	// RequireSkills are always written when the client is connected, beside
	// the fewest-folders plan (Cursor's own folder; ADR 0300).
	RequireSkills []string `json:"require_skills,omitempty"`
	// WSL are the WSL profiles this installation registered the client in,
	// each with the same folders in that profile's home (ADR 0301).
	WSL []wslFolders `json:"wsl,omitempty"`
}

// wslFolders are a client's skill and persona folders in one registered WSL
// profile, as \\wsl.localhost paths this runtime reads and writes. User is
// the Linux identity apply must use for those paths (ADR 0301): a UNC share
// alone runs as the distribution's default user.
type wslFolders struct {
	Distribution  string   `json:"distribution"`
	User          string   `json:"user,omitempty"`
	Label         string   `json:"label"`
	Skills        []string `json:"skills,omitempty"`
	Personas      []string `json:"personas,omitempty"`
	RequireSkills []string `json:"require_skills,omitempty"`
}

// wslClientFolders lists, for each registration recorded for the client, its
// folders in that profile's home. Registrations stand for connection there:
// imprint wsl setup records one and remove or disconnect drops it.
func wslClientFolders(c client, records []wslRegistration) []wslFolders {
	if c.wslSkills == nil && c.wslPersonas == nil {
		return nil
	}
	unc := func(distro string, folders []string) []string {
		var out []string
		for _, folder := range folders {
			if validLinuxPath(folder) {
				out = append(out, wslUNC(distro, folder))
			}
		}
		return out
	}
	var found []wslFolders
	seen := map[string]bool{}
	for _, r := range records {
		if r.Target != c.name || !validDistro(r.Profile.Distribution) {
			continue
		}
		f := wslFolders{Distribution: r.Profile.Distribution, User: r.User,
			Label: c.label + " in WSL " + r.Profile.Distribution}
		if r.User != "" {
			f.Label += " (" + r.User + ")"
		}
		if c.wslSkills != nil {
			f.Skills = unc(f.Distribution, c.wslSkills(r.Profile))
		}
		if c.wslPersonas != nil {
			f.Personas = unc(f.Distribution, c.wslPersonas(r.Profile))
		}
		if c.wslRequireSkills != nil {
			f.RequireSkills = unc(f.Distribution, c.wslRequireSkills(r.Profile))
		}
		key := strings.Join(append(append([]string{f.Distribution, f.User}, f.Skills...), f.Personas...), "\x00")
		if (len(f.Skills) == 0 && len(f.Personas) == 0) || seen[key] {
			continue
		}
		seen[key] = true
		found = append(found, f)
	}
	return found
}

// wslPlaces names the WSL profiles recorded for a client, for imprint clients.
func wslPlaces(name string, records []wslRegistration) []string {
	var places []string
	for _, r := range records {
		if r.Target != name {
			continue
		}
		place := "WSL " + r.Profile.Distribution
		if r.User != "" {
			place += " (" + r.User + ")"
		}
		if !slices.Contains(places, place) {
			places = append(places, place)
		}
	}
	return places
}

// Clients lists the clients Imprint connects to and whether this runtime is
// registered with each. --json is what the dashboard reads.
func Clients(args []string) {
	asJSON := len(args) == 1 && args[0] == "--json"
	if len(args) > 0 && !asJSON {
		output.Fail("Usage: istaryo clients [--json]")
	}
	project := platform.FindProjectDir()
	// Recorded only on a Windows runtime (imprint wsl). A missing journal is
	// fine (no WSL homes); an unreadable or malformed one must fail so apply
	// does not treat known WSL folders as disconnected and remove them.
	records, err := readWSLRegistrations(project)
	if err != nil {
		output.Fail("Could not read WSL client registrations: " + err.Error())
	}
	list := make([]clientStatus, 0, len(clients))
	for _, c := range clients {
		connected, err := isConnected(c, project)
		status := clientStatus{Name: c.name, Label: c.label, Connected: connected}
		if err != nil {
			status.Error = err.Error()
		}
		if c.skills != nil {
			status.Skills = c.skills()
		}
		if c.personas != nil {
			status.Personas = c.personas()
			status.PersonaFormat = c.personaFormat
		}
		if c.requireSkills != nil {
			status.RequireSkills = c.requireSkills()
		}
		status.WSL = wslClientFolders(c, records)
		list = append(list, status)
	}
	if asJSON {
		data, _ := json.MarshalIndent(list, "", "  ")
		fmt.Println(string(data))
		return
	}
	for _, s := range list {
		state := "not connected"
		if s.Connected {
			state = "connected"
		}
		if s.Error != "" {
			state += " (" + s.Error + ")"
		}
		fmt.Printf("  %-16s %-16s %s\n", s.Label, s.Name, state)
		for _, place := range wslPlaces(s.Name, records) {
			fmt.Printf("  %-16s %-16s connected in %s\n", "", "", place)
		}
	}
	fmt.Println()
	fmt.Println("  istaryo connect <name> connects one client, istaryo connect connects every installed client; istaryo disconnect disconnects the same way.")
}
