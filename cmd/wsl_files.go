package cmd

import (
	"errors"
	"fmt"
	"path"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/hunter/imprint/internal/output"
)

// wslInspect runs in the distribution and says, for each file, what is at the
// end of its links: the kind, whether this user can replace it, its
// permissions, its resolved path and, when a link leads elsewhere, the deepest
// folder there that exists, as Linux and as Windows name it.
const wslInspect = `for file do
  at=$file rest=
  while [ ! -e "$at" ] && [ ! -L "$at" ] && [ -n "$at" ]; do rest=/${at##*/}$rest; at=${at%/*}; done
  target=$(readlink -f "${at:-/}") || target=
  if [ -n "$target" ]; then target=${target%/}$rest; fi
  kind=missing mode=- writable=no windows=-
  if [ -z "$target" ]; then kind=broken
  elif [ -f "$target" ]; then kind=file mode=$(stat -c %a "$target")
  elif [ -d "$target" ]; then kind=folder
  elif [ -e "$target" ]; then kind=other; fi
  folder=$target
  while [ -n "$folder" ] && [ ! -d "$folder" ]; do
    if [ -e "$folder" ] && [ "$folder" != "$target" ]; then kind=other; fi
    folder=${folder%/*}
  done
  if [ -w "${folder:-/}" ] && { [ "$kind" != file ] || [ -w "$target" ]; }; then writable=yes; fi
  if [ -n "$target" ] && [ "$target" != "$file" ]; then windows=$(wslpath -w "${folder:-/}") || windows=; fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$kind" "$writable" "$mode" "$target" "$folder" "$windows"
done`

// wslRestoreModes gives files their permissions back, and their backups to
// their owner alone.
const wslRestoreModes = `while [ $# -gt 1 ]; do
  if [ -f "$2" ]; then chmod "$1" "$2"; fi
  for backup in "$2".imprint-*.bak; do if [ -f "$backup" ]; then chmod 600 "$backup"; fi; done
  shift 2
done`

var fileMode = regexp.MustCompile(`^[0-7]{3,4}$`)

// wslTarget is where a file of a profile really is and what is there.
type wslTarget struct {
	kind     string // file, folder, missing, other, or broken: its links lead nowhere
	writable bool
	mode     string // the file's permissions, "" when it does not exist
	linux    string // the path at the end of every link
	windows  string // the same as Windows opens it; "" when no link leads there
}

// wslFiles are the files a registration reads and writes in a profile, seen
// from inside the distribution. Windows reads a Linux symlink on
// \\wsl.localhost as missing, and everything below a linked folder too, so a
// configuration kept in a dotfiles folder would look absent and a new file
// would replace the link. Windows also replaces the files it writes, which
// leaves them readable by every user there, and these can hold API keys.
type wslFiles struct {
	profile wslProfile
	user    string
	local   func(string) string
	written []string // what setup writes for the client; empty when it writes nothing
	targets map[string]wslTarget
}

// openWSLFiles asks p's distribution about the files target's registration
// reads and writes and about the home's folder of commands; with target "",
// about that folder alone.
func openWSLFiles(p wslProfile, user, target string, local func(string) string) (*wslFiles, error) {
	f := &wslFiles{profile: p, user: user, local: local, targets: map[string]wslTarget{}}
	asked := []string{path.Dir(wslCommand(p, CommandName))}
	if dir, err := wslClientDir(p, target); err == nil && dir != "" {
		layout := wslLayoutOf(p, target, dir, "")
		written := layout.files(dir)
		asked = append(asked, written...)
		if layout.formerRules != "" {
			asked = append(asked, layout.formerRules)
		}
		if layout.grokRules {
			asked = append(asked, wslClaudeRules(p))
		}
		if !layout.idle {
			f.written = written
		}
	}
	listed, err := f.run(wslInspect, asked...)
	if err != nil {
		return nil, fmt.Errorf("reading the files of WSL %s: %w", p.Distribution, err)
	}
	lines := strings.Split(strings.TrimRight(listed, "\r\n"), "\n")
	if len(lines) != len(asked) {
		return nil, fmt.Errorf("reading the files of WSL %s: %d answers for %d files", p.Distribution, len(lines), len(asked))
	}
	for i, file := range asked {
		fields := strings.Split(strings.TrimRight(lines[i], "\r"), "\t")
		if len(fields) != 6 {
			return nil, fmt.Errorf("reading %s in WSL %s: unexpected answer", file, p.Distribution)
		}
		t := wslTarget{kind: fields[0], writable: fields[1] == "yes", linux: fields[3]}
		if fileMode.MatchString(fields[2]) {
			t.mode = fields[2]
		}
		if t.kind != "broken" && t.linux != file {
			if !filepath.IsAbs(fields[5]) || !strings.HasPrefix(t.linux, fields[4]) {
				return nil, fmt.Errorf("reading %s in WSL %s: no Windows path for %s", file, p.Distribution, t.linux)
			}
			t.windows = filepath.Join(fields[5], filepath.FromSlash(strings.TrimPrefix(t.linux, fields[4])))
		}
		f.targets[file] = t
	}
	return f, nil
}

func (f *wslFiles) run(script string, args ...string) (string, error) {
	return runWSL(wslArgs(f.profile.Distribution, f.user, append([]string{"sh", "-c", script, "imprint-files"}, args...)...)...)
}

// path is where Windows opens value: at the end of its links.
func (f *wslFiles) path(value string) string {
	if t := f.targets[value]; t.windows != "" {
		return t.windows
	}
	if t := f.targets[path.Dir(value)]; t.windows != "" {
		return filepath.Join(t.windows, path.Base(value))
	}
	return f.local(value)
}

// refused names the first file setup would write through a link it cannot
// write through. A file no link leads to is left to the write itself.
func (f *wslFiles) refused() error {
	for _, file := range f.written {
		t := f.targets[file]
		reason := ""
		switch {
		case t.kind == "broken":
			return fmt.Errorf("%s in WSL %s is behind a symbolic link that leads nowhere", file, f.profile.Distribution)
		case t.windows == "":
			continue
		case t.kind == "folder" || t.kind == "other":
			reason = "is not a file"
		case !t.writable:
			reason = "cannot be written"
		default:
			continue
		}
		return fmt.Errorf("%s in WSL %s is behind a symbolic link to %s, which %s", file, f.profile.Distribution, t.linux, reason)
	}
	return nil
}

// tellLinks names the files that are written elsewhere than where the client
// has them, since their backups are there too.
func (f *wslFiles) tellLinks() {
	for _, file := range f.written {
		if t := f.targets[file]; t.windows != "" && t.kind == "file" {
			output.Info(fmt.Sprintf("%s is behind a symbolic link; Istaryo changes %s, with a backup beside it", file, t.linux))
		}
	}
}

// restoreModes gives the files the permissions they had when f was opened.
// The scripts setup makes executable keep the ones it gave them.
func (f *wslFiles) restoreModes() error {
	var modes []string
	for _, file := range f.written {
		if t := f.targets[file]; t.mode != "" && path.Base(file) != wslLauncherName && path.Base(file) != wslPromptName {
			modes = append(modes, t.mode, t.linux)
		}
	}
	if len(modes) == 0 {
		return nil
	}
	if _, err := f.run(wslRestoreModes, modes...); err != nil {
		return fmt.Errorf("restoring the permissions of files in WSL %s: %w", f.profile.Distribution, err)
	}
	return nil
}

// registerWSLClient writes record's client into its profile through the
// links there. A client with a file it cannot write is refused before
// anything is written or recorded.
func registerWSLClient(project string, record wslRegistration, bp backendPaths, local func(string) string, makeExecutable func(string) error) error {
	files, err := openWSLFiles(record.Profile, record.User, record.Target, local)
	if err != nil {
		return err
	}
	if err := files.refused(); err != nil {
		return fmt.Errorf("%w; nothing was changed for %s", err, record.Target)
	}
	files.tellLinks()
	// Journal before mutation so even partial setup is removable.
	if err := saveWSLRegistration(project, record, false); err != nil {
		return err
	}
	if err := errors.Join(applyWSLProfile(record.Profile, bp, record.Target, files.path, makeExecutable), files.restoreModes()); err != nil {
		return err
	}
	return settleWSLGrokRules(project, record.Profile, local)
}

// unregisterWSLClient takes record's client out of its profile. With
// keepForeign, a profile whose launcher another installation wrote keeps its
// files and only leaves the records.
func unregisterWSLClient(project string, record wslRegistration, local func(string) string, keepForeign bool) error {
	dir, err := wslClientDir(record.Profile, record.Target)
	if err != nil {
		return err
	}
	files, err := openWSLFiles(record.Profile, record.User, record.Target, local)
	if err != nil {
		return err
	}
	foreign := false
	if keepForeign {
		launcher, err := readWSLFile(files.path(path.Join(dir, wslLauncherName)))
		if err != nil {
			return err
		}
		// A newer/different installation owns the shared launcher now.
		foreign = launcher.exists && !strings.Contains(launcher.content, shellQuote(wslBridge(project)))
	}
	if foreign {
		output.Skip("Preserving another runtime's WSL bridge in " + record.Profile.Distribution)
	} else if err := errors.Join(removeWSLProfile(record.Profile, record.Target, files.path), files.restoreModes()); err != nil {
		return err
	}
	if err := settleWSLGrokRules(project, record.Profile, local); err != nil {
		return err
	}
	if err := releaseWSLCommand(project, record, files.path); err != nil {
		return err
	}
	return saveWSLRegistration(project, record, true)
}
