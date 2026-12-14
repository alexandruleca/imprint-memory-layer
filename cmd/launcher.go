package cmd

import (
	_ "embed"
	"os"
	"path/filepath"
	"strings"
)

// Setup adds Istaryo to the system's app launcher, so it can be searched for
// and started like any app. The entry runs `imprint ui open`, which starts the
// dashboard or shows the one already running. The Windows installer and the
// macOS package bring their own (a Start Menu entry, /Applications/Istaryo.app);
// setup adds one on Linux and for a CLI install on macOS.

// launcherIcon is site/public/logo.svg (launcher_test.go keeps them equal).
//
//go:embed launcher_icon.svg
var launcherIcon []byte

// launcherMarker names the installation a macOS launcher app belongs to, in
// its script, so uninstall and updates remove only their own.
const launcherMarker = "# imprint-project: "

// The macOS apps are Istaryo.app: the package's in /Applications and a CLI
// install's in ~/Applications. Releases before the rename (ADR 0430) named
// both Imprint.app; updates retire those copies (ADR 0434).
const (
	macAppName       = "Istaryo.app"
	legacyMacAppName = "Imprint.app"
)

// launcherPathUnsafe reports a path the launcher could not quote reliably for
// every desktop's parser; setup then leaves the launcher out and says so.
func launcherPathUnsafe(paths ...string) bool {
	for _, p := range paths {
		if strings.ContainsAny(p, "\"`$\\'\n\r") {
			return true
		}
	}
	return false
}

// removeLauncherApp removes a macOS launcher app that setup wrote for
// project, and leaves any other app, ours for another installation or not
// made by setup at all.
func removeLauncherApp(app, project string) (bool, error) {
	content, err := os.ReadFile(filepath.Join(app, "Contents", "MacOS", "imprint-open"))
	if os.IsNotExist(err) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if !strings.Contains(string(content), "\n"+launcherMarker+project+"\n") {
		return false, nil
	}
	return true, os.RemoveAll(app)
}

// retireLegacyAppLink removes applications/Imprint.app when it is the link to
// Istaryo.app that the package's postinstall puts in place of a release from
// before the rename. That release's updater goes on to run the new binary
// through the old path, so the link stays while inUse finds a process that
// runs from it; a real app or any other link is not this one to remove.
func retireLegacyAppLink(applications string, inUse func(path string) bool) (bool, error) {
	link := filepath.Join(applications, legacyMacAppName)
	target, err := os.Readlink(link)
	if err != nil || (target != macAppName && target != filepath.Join(applications, macAppName)) {
		return false, nil
	}
	if inUse(link) {
		return false, nil
	}
	if err := os.Remove(link); err != nil {
		return false, err
	}
	return true, nil
}

// runsFrom reports whether a process runs a file under dir or names a path
// under it in its command line, as an older updater, its setup or a desktop
// app started from it does. It answers true when processes cannot be listed.
// macOS paths are case-insensitive by default, so the match is too.
func runsFrom(dir string) bool {
	procs, err := listProcesses()
	if err != nil {
		return true
	}
	under := strings.ToLower(filepath.Clean(dir)) + string(filepath.Separator)
	for _, p := range procs {
		if strings.HasPrefix(strings.ToLower(p.Exe), under) || strings.Contains(strings.ToLower(p.Cmdline), under) {
			return true
		}
	}
	return false
}
