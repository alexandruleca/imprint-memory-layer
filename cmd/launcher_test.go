package cmd

import (
	"bytes"
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

func TestLauncherIconIsTheSiteLogo(t *testing.T) {
	logo, err := os.ReadFile(filepath.Join("..", "site", "public", "logo.svg"))
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(logo, launcherIcon) {
		t.Fatal("cmd/launcher_icon.svg differs from site/public/logo.svg; copy the logo again")
	}
}

func TestLauncherRefusesPathsItCannotQuote(t *testing.T) {
	for _, path := range []string{`/home/a"b/imprint`, "/home/$USER/imprint", `C:\imprint`, "/home/it's/imprint", "/home/a\nb"} {
		if !launcherPathUnsafe("/home/me/.local/share/imprint", path) {
			t.Errorf("%q should be refused", path)
		}
	}
	if launcherPathUnsafe("/home/me/My Apps/imprint", "/home/me/My Apps/imprint/bin/imprint") {
		t.Error("spaces are quoted, not refused")
	}
}

// Updates remove a macOS launcher app only when this installation's setup
// wrote it (ADR 0434).
func TestRemoveLauncherAppTakesOnlyThisInstallationsApp(t *testing.T) {
	dir := t.TempDir()
	app := func(name, script string) string {
		t.Helper()
		path := filepath.Join(dir, name)
		if err := os.MkdirAll(filepath.Join(path, "Contents", "MacOS"), 0o755); err != nil {
			t.Fatal(err)
		}
		if script != "" {
			if err := os.WriteFile(filepath.Join(path, "Contents", "MacOS", "imprint-open"), []byte(script), 0o755); err != nil {
				t.Fatal(err)
			}
		}
		return path
	}
	ours := app("ours.app", "#!/bin/sh\n"+launcherMarker+"/home/me/.local/share/imprint\nexec x ui open\n")
	other := app("other.app", "#!/bin/sh\n"+launcherMarker+"/home/me/.local/share/imprint2\nexec x ui open\n")
	foreign := app("foreign.app", "")
	for _, path := range []string{other, foreign, filepath.Join(dir, "absent.app")} {
		if removed, err := removeLauncherApp(path, "/home/me/.local/share/imprint"); removed || err != nil {
			t.Errorf("%s: removed=%v err=%v", path, removed, err)
		}
	}
	for _, path := range []string{other, foreign} {
		if _, err := os.Stat(path); err != nil {
			t.Errorf("%s was removed", path)
		}
	}
	if removed, err := removeLauncherApp(ours, "/home/me/.local/share/imprint"); !removed || err != nil {
		t.Fatalf("removed=%v err=%v", removed, err)
	}
	if _, err := os.Stat(ours); !os.IsNotExist(err) {
		t.Fatal("this installation's app is still there")
	}
}

// An update from a release before the rename leaves /Applications/Imprint.app
// as a link to Istaryo.app for that release's updater, which runs the new
// binary through it; the link goes once nothing runs from it (ADR 0434).
func TestRetireLegacyAppLinkRemovesOnlyTheUnusedLinkToIstaryo(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("symbolic links need a privilege on Windows; this runs on macOS")
	}
	applications := t.TempDir()
	if err := os.MkdirAll(filepath.Join(applications, macAppName, "Contents"), 0o755); err != nil {
		t.Fatal(err)
	}
	legacy := filepath.Join(applications, legacyMacAppName)
	idle := func(string) bool { return false }
	busy := func(path string) bool {
		if path != legacy {
			t.Errorf("asked about %s", path)
		}
		return true
	}

	for _, target := range []string{macAppName, filepath.Join(applications, macAppName)} {
		if err := os.Symlink(target, legacy); err != nil {
			t.Fatal(err)
		}
		if removed, err := retireLegacyAppLink(applications, busy); removed || err != nil {
			t.Fatalf("in use: removed=%v err=%v", removed, err)
		}
		if _, err := os.Lstat(legacy); err != nil {
			t.Fatal("removed the link while a process ran from it")
		}
		if removed, err := retireLegacyAppLink(applications, idle); !removed || err != nil {
			t.Fatalf("%s: removed=%v err=%v", target, removed, err)
		}
		if _, err := os.Lstat(legacy); !os.IsNotExist(err) {
			t.Fatal("the link is still there")
		}
	}

	// A link elsewhere, a real Imprint.app and no Imprint.app are not this link.
	if err := os.Symlink("Somewhere.app", legacy); err != nil {
		t.Fatal(err)
	}
	if removed, _ := retireLegacyAppLink(applications, idle); removed {
		t.Fatal("removed a link to another app")
	}
	_ = os.Remove(legacy)
	if err := os.MkdirAll(filepath.Join(legacy, "Contents"), 0o755); err != nil {
		t.Fatal(err)
	}
	if removed, _ := retireLegacyAppLink(applications, idle); removed {
		t.Fatal("removed a real app")
	}
	if removed, err := retireLegacyAppLink(t.TempDir(), idle); removed || err != nil {
		t.Fatalf("no Imprint.app: removed=%v err=%v", removed, err)
	}
}

func TestRunsFromFindsAProcessUnderAFolder(t *testing.T) {
	exe, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	if !runsFrom(filepath.Dir(exe)) {
		t.Errorf("this test runs from %s", filepath.Dir(exe))
	}
	if runsFrom(t.TempDir()) {
		t.Error("a new folder has no process")
	}
}
