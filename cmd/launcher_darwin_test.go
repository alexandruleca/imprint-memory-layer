//go:build darwin

package cmd

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestMacLauncherAppOpensIstaryoForACLIInstall(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	project := filepath.Join(home, ".local", "share", "imprint")
	bin := filepath.Join(project, "bin", "imprint")
	installLauncher(project, bin)

	app := filepath.Join(home, "Applications", "Istaryo.app")
	script, err := os.ReadFile(filepath.Join(app, "Contents", "MacOS", "imprint-open"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(script), "exec '"+bin+"' ui open") {
		t.Errorf("script does not open Istaryo:\n%s", script)
	}
	if info, _ := os.Stat(filepath.Join(app, "Contents", "MacOS", "imprint-open")); info.Mode()&0111 == 0 {
		t.Error("script is not executable")
	}
	plist, err := os.ReadFile(filepath.Join(app, "Contents", "Info.plist"))
	if err != nil || !strings.Contains(string(plist), "<string>imprint-open</string>") || !strings.Contains(string(plist), "<string>Istaryo</string>") {
		t.Fatalf("plist: %v\n%s", err, plist)
	}

	if err := removeLauncher(filepath.Join(home, "other")); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(app); err != nil {
		t.Fatal("another installation's uninstall removed the app")
	}
	if err := removeLauncher(project); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(app); !os.IsNotExist(err) {
		t.Fatal("app left behind")
	}
}

func TestMacLauncherSkipsThePackageAndForeignApps(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	app := filepath.Join(home, "Applications", "Istaryo.app")

	installLauncher("/Applications/Istaryo.app/Contents/Resources/imprint", "/Applications/Istaryo.app/Contents/Resources/imprint/bin/imprint")
	if _, err := os.Stat(app); !os.IsNotExist(err) {
		t.Fatal("a package install got a second app")
	}

	if err := os.MkdirAll(app, 0755); err != nil {
		t.Fatal(err)
	}
	installLauncher(filepath.Join(home, "imprint"), filepath.Join(home, "imprint", "bin", "imprint"))
	if _, err := os.Stat(filepath.Join(app, "Contents", "MacOS", "imprint-open")); !os.IsNotExist(err) {
		t.Fatal("overwrote an Istaryo.app setup did not make")
	}
}

// An update from a release before the rename replaces the CLI install's
// ~/Applications/Imprint.app with Istaryo.app, and keeps one it did not write.
func TestMacLauncherReplacesItsImprintApp(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	project := filepath.Join(home, ".local", "share", "imprint")
	bin := filepath.Join(project, "bin", "imprint")
	legacy := filepath.Join(home, "Applications", "Imprint.app")
	writeScript := func(content string) {
		t.Helper()
		if err := os.MkdirAll(filepath.Join(legacy, "Contents", "MacOS"), 0755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(legacy, "Contents", "MacOS", "imprint-open"), []byte(content), 0755); err != nil {
			t.Fatal(err)
		}
	}
	writeScript("#!/bin/sh\n" + launcherMarker + filepath.Join(home, "other") + "\nexec x ui open\n")
	installLauncher(project, bin)
	if _, err := os.Stat(legacy); err != nil {
		t.Fatal("removed another installation's Imprint.app")
	}
	writeScript(launcherScript(project, bin))
	installLauncher(project, bin)
	if _, err := os.Stat(legacy); !os.IsNotExist(err) {
		t.Fatal("left this installation's Imprint.app beside Istaryo.app")
	}
	if _, err := os.Stat(filepath.Join(home, "Applications", "Istaryo.app", "Contents", "MacOS", "imprint-open")); err != nil {
		t.Fatal(err)
	}

	writeScript(launcherScript(project, bin))
	if err := removeLauncher(project); err != nil {
		t.Fatal(err)
	}
	for _, app := range []string{legacy, filepath.Join(home, "Applications", "Istaryo.app")} {
		if _, err := os.Stat(app); !os.IsNotExist(err) {
			t.Errorf("uninstall left %s", app)
		}
	}
}
