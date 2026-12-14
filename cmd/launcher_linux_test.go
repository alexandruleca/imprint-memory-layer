//go:build linux

package cmd

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func launcherHome(t *testing.T) string {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("XDG_DATA_HOME", "")
	t.Setenv("PATH", "") // no update-desktop-database: the files alone count
	return home
}

func TestLinuxLauncherOpensIstaryoFromTheApplicationMenu(t *testing.T) {
	home := launcherHome(t)
	project := filepath.Join(home, "My Apps", "imprint")
	bin := filepath.Join(project, "bin", "imprint")
	installLauncher(project, bin)

	entry := filepath.Join(home, ".local", "share", "applications", "imprint.desktop")
	icon := filepath.Join(home, ".local", "share", "icons", "hicolor", "scalable", "apps", "imprint.svg")
	content, err := os.ReadFile(entry)
	if err != nil {
		t.Fatal(err)
	}
	for _, line := range []string{"[Desktop Entry]\n", "\nType=Application\n", "\nName=Istaryo\n",
		"\nExec=\"" + bin + "\" ui open\n", "\nTryExec=" + bin + "\n", "\nIcon=" + icon + "\n",
		"\nTerminal=false\n", "\nX-Imprint-Project=" + project + "\n"} {
		if !strings.Contains(string(content), line) {
			t.Errorf("entry lacks %q:\n%s", line, content)
		}
	}
	if got, _ := os.ReadFile(icon); !bytes.Equal(got, launcherIcon) {
		t.Error("icon not installed")
	}

	// Setup again changes nothing; uninstall of another installation leaves it.
	installLauncher(project, bin)
	if again, _ := os.ReadFile(entry); !bytes.Equal(again, content) {
		t.Error("a second setup rewrote the entry")
	}
	if err := removeLauncher(filepath.Join(home, "other")); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(entry); err != nil {
		t.Fatal("another installation's uninstall removed the entry")
	}
	if err := removeLauncher(project); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{entry, icon} {
		if _, err := os.Stat(path); !os.IsNotExist(err) {
			t.Errorf("%s left behind", path)
		}
	}
	if err := removeLauncher(project); err != nil {
		t.Fatal("removing an absent launcher:", err)
	}
}

// Setup after an update rewrites the entry a release before the rename wrote,
// in the same file, so the menu has one entry, named Istaryo (ADR 0434).
func TestLinuxLauncherRenamesTheEntryOfAReleaseBeforeIstaryo(t *testing.T) {
	home := launcherHome(t)
	project := filepath.Join(home, ".local", "share", "imprint")
	bin := filepath.Join(project, "bin", "imprint")
	entry, icon := launcherPaths()
	old := strings.Replace(desktopEntry(project, bin, icon), "Name=Istaryo\n", "Name=Imprint\n", 1)
	if err := writeLauncherFile(entry, []byte(old)); err != nil {
		t.Fatal(err)
	}
	installLauncher(project, bin)
	content, err := os.ReadFile(entry)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(content), "\nName=Istaryo\n") || strings.Contains(string(content), "Name=Imprint") {
		t.Fatalf("entry not renamed:\n%s", content)
	}
	entries, _ := os.ReadDir(filepath.Dir(entry))
	if len(entries) != 1 {
		t.Fatalf("menu holds %d entries", len(entries))
	}
}

func TestLinuxLauncherFollowsXDGDataHome(t *testing.T) {
	launcherHome(t)
	data := t.TempDir()
	t.Setenv("XDG_DATA_HOME", data)
	installLauncher("/opt/imprint", "/opt/imprint/bin/imprint")
	if _, err := os.Stat(filepath.Join(data, "applications", "imprint.desktop")); err != nil {
		t.Fatal(err)
	}
}

func TestLinuxLauncherLeavesOutAnUnquotablePath(t *testing.T) {
	home := launcherHome(t)
	installLauncher("/opt/$imprint", "/opt/$imprint/bin/imprint")
	if _, err := os.Stat(filepath.Join(home, ".local", "share", "applications", "imprint.desktop")); !os.IsNotExist(err) {
		t.Fatal("wrote an entry for a path it cannot quote")
	}
}
