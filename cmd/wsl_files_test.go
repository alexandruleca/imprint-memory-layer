package cmd

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"testing"

	"github.com/hunter/imprint/internal/instructions"
)

// answerWSL stands in for a distribution whose files local maps: it answers
// wslpath and what openWSLFiles asks. links are its symbolic links, which
// only the distribution sees: on disk, as Windows reads \\wsl.localhost,
// there is nothing at a link's path.
func answerWSL(local func(string) string, links map[string]string) func(...string) (string, error) {
	return func(args ...string) (string, error) {
		i := slices.Index(args, "imprint-files")
		if i < 0 {
			return local(args[len(args)-1]), nil
		}
		if args[i-1] != wslInspect {
			return "", nil
		}
		var answer strings.Builder
		for _, file := range args[i+1:] {
			target, kind, windows := file, "missing", "-"
			for link, to := range links {
				if file == link || strings.HasPrefix(file, link+"/") {
					target = strings.TrimSuffix(to+strings.TrimPrefix(file, link), "/")
				}
			}
			if info, err := os.Stat(local(target)); err == nil && info.IsDir() {
				kind = "folder"
			} else if err == nil {
				kind = "file"
			}
			if target != file {
				windows = local(path.Dir(target))
			}
			fmt.Fprintf(&answer, "%s\tyes\t-\t%s\t%s\t%s\n", kind, target, path.Dir(target), windows)
		}
		return answer.String(), nil
	}
}

// runHere runs the distribution's commands on this Linux.
func runHere(t *testing.T) {
	t.Helper()
	if runtime.GOOS != "linux" {
		t.Skip("runs the distribution's shell commands here")
	}
	bin := t.TempDir()
	if err := os.WriteFile(filepath.Join(bin, "wslpath"), []byte("#!/bin/sh\nprintf '%s\\n' \"$2\"\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = func(args ...string) (string, error) {
		command := args[slices.Index(args, "--exec")+1:]
		out, err := exec.Command(command[0], command[1:]...).CombinedOutput()
		return string(out), err
	}
}

// A configuration kept in a dotfiles folder is a symbolic link in the
// client's own, which Windows reads as missing. Registering and removing a
// client changes the file at its end and keeps what the person wrote there;
// nothing takes the link's place.
func TestWSLRegistrationWritesThroughLinksWindowsReadsAsMissing(t *testing.T) {
	p := wslProfile{Distribution: "Ubuntu", Home: "/home/me", ClaudeHome: "/home/me/.claude", CodexHome: "/home/me/.codex",
		GrokHome: "/home/me/.grok", OpenCodeHome: "/home/me/.config/opencode"}
	for _, c := range []struct {
		target, registry, content, rules string
		keep                             []string
		folder                           string // linked as a whole
	}{
		{"grok", "/home/me/.grok/config.toml", "# mine\n[model.own]\napi_key = \"k\"\n", "/home/me/.grok/rules/imprint.md", []string{"# mine", `api_key = "k"`}, "/home/me/.grok/rules"},
		{"opencode", "/home/me/.config/opencode/opencode.json", `{"provider":{"own":{"options":{"apiKey":"k"}}}}`, "/home/me/.config/opencode/imprint.md", []string{`"apiKey": "k"`}, "/home/me/.config/opencode/plugins"},
		{"codex", "/home/me/.codex/config.toml", "model = \"own\"\n", "/home/me/.codex/AGENTS.md", []string{`model = "own"`}, ""},
		{"claude-code", "/home/me/.claude.json", `{"mcpServers":{"own":{"command":"x"}}}`, "/home/me/.claude/CLAUDE.md", []string{`"own"`}, ""},
	} {
		t.Run(c.target, func(t *testing.T) {
			root := t.TempDir()
			project := filepath.Join(root, "runtime")
			local := func(value string) string { return filepath.Join(root, "linux", filepath.FromSlash(value)) }
			links := map[string]string{c.registry: "/home/me/dotfiles/config", c.rules: "/home/me/dotfiles/rules.md"}
			if c.folder != "" {
				delete(links, c.rules)
				links[c.folder] = "/home/me/dotfiles/folder"
				if err := os.MkdirAll(local("/home/me/dotfiles/folder"), 0o755); err != nil {
					t.Fatal(err)
				}
			} else {
				writeCleanupFixture(t, local("/home/me/dotfiles/rules.md"), "My rules.\n")
			}
			config := local("/home/me/dotfiles/config")
			writeCleanupFixture(t, config, c.content)
			old := runWSL
			t.Cleanup(func() { runWSL = old })
			runWSL = answerWSL(local, links)

			bp := backendPaths{ProjectDir: project, VenvPython: filepath.Join(project, "python"), DataDir: filepath.Join(project, "data")}
			record := wslRegistration{Profile: p, Target: c.target}
			if err := registerWSLClient(project, record, bp, local, func(string) error { return nil }); err != nil {
				t.Fatal(err)
			}
			nothingAtTheLinks := func() {
				t.Helper()
				for link := range links {
					if _, err := os.Lstat(local(link)); !os.IsNotExist(err) {
						t.Fatalf("a file took the place of the link %s", link)
					}
				}
			}
			nothingAtTheLinks()
			connected, _ := os.ReadFile(config)
			for _, want := range append([]string{"imprint-wsl"}, c.keep...) {
				if !strings.Contains(string(connected), want) {
					t.Fatalf("the linked configuration lacks %q:\n%s", want, connected)
				}
			}
			if c.folder == "" {
				if rules, _ := os.ReadFile(local("/home/me/dotfiles/rules.md")); !strings.Contains(string(rules), "My rules.") || !strings.Contains(string(rules), instructions.MarkerStart) {
					t.Fatalf("linked rules: %s", rules)
				}
			} else if entries, _ := os.ReadDir(local("/home/me/dotfiles/folder")); len(entries) != 1 {
				t.Fatalf("the linked folder holds %v", entries)
			}

			if err := unregisterWSLClient(project, record, local, true); err != nil {
				t.Fatal(err)
			}
			nothingAtTheLinks()
			left, _ := os.ReadFile(config)
			if strings.Contains(string(left), "imprint") || !strings.Contains(string(left), c.keep[0]) {
				t.Fatalf("after removal:\n%s", left)
			}
			if c.folder == "" {
				if rules, _ := os.ReadFile(local("/home/me/dotfiles/rules.md")); strings.TrimSpace(string(rules)) != "My rules." {
					t.Fatalf("rules after removal: %q", rules)
				}
			}
		})
	}
}

// Claude Code's block behind a link still reaches Grok, so Grok gets no
// second copy of it.
func TestWSLGrokSeesClaudeCodesRulesBehindALink(t *testing.T) {
	root := t.TempDir()
	project := filepath.Join(root, "runtime")
	local := func(value string) string { return filepath.Join(root, "linux", filepath.FromSlash(value)) }
	p := wslProfile{Distribution: "Ubuntu", Home: "/home/me", ClaudeHome: "/home/me/.claude", GrokHome: "/home/me/.grok"}
	writeCleanupFixture(t, local("/dot/CLAUDE.md"), "Mine.\n")
	writeCleanupFixture(t, local("/home/me/.grok/config.toml"), "")
	old := runWSL
	t.Cleanup(func() { runWSL = old })
	runWSL = answerWSL(local, map[string]string{"/home/me/.claude/CLAUDE.md": "/dot/CLAUDE.md"})
	bp := backendPaths{ProjectDir: project, VenvPython: "python", DataDir: filepath.Join(project, "data")}
	own := local("/home/me/.grok/rules/imprint.md")
	for _, step := range []struct {
		target   string
		register bool
		own      bool
	}{{"grok", true, true}, {"claude-code", true, false}, {"grok", true, false}, {"claude-code", false, true}} {
		record := wslRegistration{Profile: p, Target: step.target}
		var err error
		if step.register {
			err = registerWSLClient(project, record, bp, local, func(string) error { return nil })
		} else {
			err = unregisterWSLClient(project, record, local, false)
		}
		if err != nil {
			t.Fatal(err)
		}
		if _, err := os.Stat(own); (err == nil) != step.own {
			t.Fatalf("after %+v Grok's own rule: %v", step, err)
		}
	}
}

// Setting up another client brings Grok's rules in line, which does not
// replace a link there that cannot be written through.
func TestWSLGrokRulesLeaveABrokenLinkAlone(t *testing.T) {
	runHere(t)
	home, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	here := func(value string) string { return value }
	project := filepath.Join(home, "runtime")
	p := wslProfile{Distribution: "Ubuntu", Home: home, ClaudeHome: filepath.Join(home, ".claude"), GrokHome: filepath.Join(home, ".grok")}
	bp := backendPaths{ProjectDir: project, VenvPython: "python", DataDir: filepath.Join(project, "data")}
	for _, target := range []string{"claude-code", "grok"} {
		if err := registerWSLClient(project, wslRegistration{Profile: p, Target: target}, bp, here, func(string) error { return nil }); err != nil {
			t.Fatal(err)
		}
	}
	rule := filepath.Join(p.GrokHome, "rules", "imprint.md")
	if err := errors.Join(os.MkdirAll(filepath.Dir(rule), 0o755), os.Symlink(rule, rule)); err != nil {
		t.Fatal(err)
	}
	if err := unregisterWSLClient(project, wslRegistration{Profile: p, Target: "claude-code"}, here, true); err != nil {
		t.Fatal(err)
	}
	if now, err := os.Readlink(rule); err != nil || now != rule {
		t.Fatalf("the link became %q %v", now, err)
	}
}

// The distribution's own answers, against real links: a file, a folder, a
// link that leads nowhere, one to a folder, one into a folder that cannot be
// written, and permissions.
func TestWSLFilesAskTheDistribution(t *testing.T) {
	runHere(t)
	home, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	here := func(value string) string { return value }
	p := wslProfile{Distribution: "Ubuntu", Home: home, GrokHome: filepath.Join(home, ".grok"), CodexHome: filepath.Join(home, ".codex")}
	config, dot := filepath.Join(p.GrokHome, "config.toml"), filepath.Join(home, "dot files")
	writeCleanupFixture(t, filepath.Join(dot, "grok.toml"), "[models]\n")
	writeCleanupFixture(t, filepath.Join(dot, "locked", "grok.toml"), "[models]\n")
	if err := errors.Join(os.MkdirAll(filepath.Join(dot, "hooks"), 0o755), os.MkdirAll(p.GrokHome, 0o755), os.MkdirAll(p.CodexHome, 0o755),
		os.Symlink(filepath.Join(dot, "hooks"), filepath.Join(p.GrokHome, "hooks")), os.Symlink(dot, filepath.Join(home, ".local")), os.Chmod(filepath.Join(dot, "grok.toml"), 0o640)); err != nil {
		t.Fatal(err)
	}
	open := func(link string) *wslFiles {
		t.Helper()
		os.Remove(config)
		if err := os.Symlink(link, config); err != nil {
			t.Fatal(err)
		}
		files, err := openWSLFiles(p, "", "grok", here)
		if err != nil {
			t.Fatal(err)
		}
		return files
	}

	files := open("../dot files/grok.toml")
	if err := files.refused(); err != nil {
		t.Fatal(err)
	}
	for value, want := range map[string]string{
		config: filepath.Join(dot, "grok.toml"),
		filepath.Join(p.GrokHome, "hooks", "imprint.json"): filepath.Join(dot, "hooks", "imprint.json"),
		filepath.Join(p.GrokHome, "rules", "imprint.md"):   filepath.Join(p.GrokHome, "rules", "imprint.md"),
		filepath.Join(p.GrokHome, "imprint-wsl"):           filepath.Join(p.GrokHome, "imprint-wsl"),
		filepath.Join(home, ".local", "bin", "istaryo"):    filepath.Join(dot, "bin", "istaryo"),
	} {
		if got := files.path(value); got != want {
			t.Errorf("%s is at %s, want %s", value, got, want)
		}
	}

	// As Windows leaves it: replaced, readable by everyone, with a backup.
	target, backup := files.path(config), files.path(config)+".imprint-1.bak"
	if err := errors.Join(os.Remove(target), os.WriteFile(target, []byte("new"), 0o644), os.WriteFile(backup, []byte("old"), 0o644), os.Chmod(target, 0o644), os.Chmod(backup, 0o644),
		files.restoreModes()); err != nil {
		t.Fatal(err)
	}
	for file, want := range map[string]os.FileMode{target: 0o640, backup: 0o600} {
		if info, err := os.Stat(file); err != nil || info.Mode().Perm() != want {
			t.Errorf("%s: %v %v, want %v", file, info.Mode().Perm(), err, want)
		}
	}

	// A link to a file that is still to come is followed too.
	if files := open(filepath.Join(dot, "new.toml")); files.refused() != nil || files.path(config) != filepath.Join(dot, "new.toml") {
		t.Errorf("a link to a new file: %v, %s", files.refused(), files.path(config))
	}
	refusals := map[string]string{
		filepath.Join(home, "gone", "away", "grok.toml"): "leads nowhere",
		config: "leads nowhere",
		dot:    "is not a file",
	}
	if os.Getuid() != 0 {
		if err := os.Chmod(filepath.Join(dot, "locked"), 0o555); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { os.Chmod(filepath.Join(dot, "locked"), 0o755) })
		refusals[filepath.Join(dot, "locked", "grok.toml")] = "cannot be written"
	}
	project := filepath.Join(home, "runtime")
	for link, want := range refusals {
		err := open(link).refused()
		if err == nil || !strings.Contains(err.Error(), config) || !strings.Contains(err.Error(), want) {
			t.Errorf("a link to %s: %v, want %q", link, err, want)
		}
		// The client is skipped whole: nothing is written or recorded.
		err = registerWSLClient(project, wslRegistration{Profile: p, Target: "grok"}, backendPaths{ProjectDir: project}, here, func(string) error { return nil })
		if err == nil || !strings.Contains(err.Error(), "nothing was changed for grok") {
			t.Errorf("registering with a link to %s: %v", link, err)
		}
		if now, err := os.Readlink(config); err != nil || now != link {
			t.Errorf("the link to %s became %q %v", link, now, err)
		}
	}
	if _, err := os.Stat(filepath.Join(p.GrokHome, "imprint-wsl")); !os.IsNotExist(err) {
		t.Error("a refused client got its launcher")
	}
	if records, err := readWSLRegistrations(project); err != nil || len(records) != 0 {
		t.Errorf("a refused client was recorded: %+v %v", records, err)
	}
}
