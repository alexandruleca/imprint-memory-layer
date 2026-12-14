package cmd

import (
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
)

// The command is istaryo; imprint stays a permanent alias that runs the same
// binary, so hooks, scripts and client registrations that name it keep
// working (ADR 0433). Release archives still carry bin/imprint[.exe], and
// bin/istaryo beside it: a link to it on Linux and macOS, a copy on Windows.
const (
	CommandName       = "istaryo"
	LegacyCommandName = "imprint"
)

// InvokedName is the command a person ran: istaryo through its link or copy,
// imprint for every other name of the binary (bin/imprint, a checkout's
// bin/imprint-linux-amd64, build/imprint).
func InvokedName(arg0 string) string {
	base := strings.ToLower(filepath.Base(strings.ReplaceAll(arg0, `\`, "/")))
	if strings.TrimSuffix(base, ".exe") == CommandName {
		return CommandName
	}
	return LegacyCommandName
}

// canonicalBinary is imprint's binary for a path of the istaryo alias beside
// it, so what setup records (shell aliases, launchers, the WSL bridge) names
// the file every release ships. On Linux and macOS the alias is a link and
// resolving it already gives imprint's binary; on Windows it is a copy.
func canonicalBinary(exe string) string {
	dir, base := filepath.Split(exe)
	if InvokedName(base) != CommandName {
		return exe
	}
	legacy := filepath.Join(dir, LegacyCommandName+filepath.Ext(base))
	if platform.FileExists(legacy) {
		return legacy
	}
	return exe
}

// aliasBinary is the istaryo file beside imprint's binary, when the release
// ships one, so a shell alias runs the command under its own name.
func aliasBinary(bin string) string {
	alias := filepath.Join(filepath.Dir(bin), CommandName+filepath.Ext(bin))
	if filepath.Base(bin) == LegacyCommandName+filepath.Ext(bin) && platform.FileExists(alias) {
		return alias
	}
	return bin
}

// ensureAliasBinary puts istaryo beside bin, imprint's binary, when the
// release installed did not ship it: a relative link on Linux and macOS and
// a copy on Windows (goos), as release archives carry it.
func ensureAliasBinary(bin, goos string) error {
	alias := filepath.Join(filepath.Dir(bin), CommandName+filepath.Ext(bin))
	if _, err := os.Lstat(alias); !errors.Is(err, os.ErrNotExist) {
		return err
	}
	if goos != "windows" {
		return os.Symlink(filepath.Base(bin), alias)
	}
	in, err := os.Open(bin)
	if err != nil {
		return err
	}
	defer in.Close()
	out, err := os.OpenFile(alias, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o755)
	if err != nil {
		return err
	}
	if _, err := io.Copy(out, in); err != nil {
		out.Close()
		os.Remove(alias)
		return err
	}
	return out.Close()
}

// aliasLink is what linkAliasCommand, or installWSLAlias in a WSL home,
// found or did.
type aliasLink int

const (
	aliasAbsent  aliasLink = iota // no imprint of this installation's beside it
	aliasForeign                  // istaryo there does not run Imprint, and stays
	aliasPresent                  // istaryo there already runs this installation
	aliasLinked                   // istaryo now runs this installation
)

// linkAliasCommand puts istaryo beside an imprint link in dir that runs bin:
// install.sh links both into ~/.local/bin, and an older release's update
// refreshes only imprint's link before it runs this release's setup. A
// Windows installation's WSL bridge there follows imprint to bin (ADR 0433);
// another file, or a working link to something else, keeps its place.
func linkAliasCommand(dir, bin string) (aliasLink, error) {
	legacy := filepath.Join(dir, LegacyCommandName)
	if info, err := os.Lstat(legacy); err != nil || info.Mode()&os.ModeSymlink == 0 || !sameFile(legacy, bin) {
		return aliasAbsent, nil
	}
	alias := filepath.Join(dir, CommandName)
	info, err := os.Lstat(alias)
	switch {
	case errors.Is(err, os.ErrNotExist):
	case err != nil:
		return aliasAbsent, err
	case info.Mode().IsRegular():
		// A Windows installation's WSL bridge, written while imprint here
		// ran that installation too (installWSLAlias), follows imprint to
		// this one; any other file stays.
		content, err := os.ReadFile(alias)
		if err != nil {
			return aliasAbsent, err
		}
		if !strings.Contains(string(content), wslBridgeMarker) {
			return aliasForeign, nil
		}
		if err := os.Remove(alias); err != nil {
			return aliasAbsent, err
		}
	case info.Mode()&os.ModeSymlink == 0:
		return aliasForeign, nil
	case sameFile(alias, bin):
		return aliasPresent, nil
	default:
		// A link an Imprint binary that moved left dangling is ours to point
		// at this one; a working link to something else is not.
		target, err := os.Readlink(alias)
		if err != nil {
			return aliasAbsent, err
		}
		if _, statErr := os.Stat(alias); statErr == nil || filepath.Base(target) != LegacyCommandName {
			return aliasForeign, nil
		}
		if err := os.Remove(alias); err != nil {
			return aliasAbsent, err
		}
	}
	if err := os.Symlink(bin, alias); err != nil {
		return aliasAbsent, err
	}
	return aliasLinked, nil
}

// sameFile reports whether path, following links, is the file bin.
func sameFile(path, bin string) bool {
	a, err := os.Stat(path)
	if err != nil {
		return false
	}
	b, err := os.Stat(bin)
	return err == nil && os.SameFile(a, b)
}

// setupCommandLinks gives the istaryo command its place on PATH beside
// imprint's in ~/.local/bin.
func setupCommandLinks(bin string) {
	dir := filepath.Join(platform.HomeDir(), ".local", "bin")
	alias := filepath.Join(dir, CommandName)
	switch state, err := linkAliasCommand(dir, bin); {
	case err != nil:
		output.Warn("Could not link " + alias + ": " + err.Error())
	case state == aliasLinked:
		output.Success("Linked " + alias + " → " + bin)
	case state == aliasPresent:
		output.Skip(CommandName + " command in " + dir)
	case state == aliasForeign:
		output.Warn("Left " + alias + " as it is: it does not run Imprint")
	}
}
