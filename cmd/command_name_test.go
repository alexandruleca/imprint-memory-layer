package cmd

import (
	"archive/tar"
	"archive/zip"
	"bytes"
	"compress/gzip"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"github.com/hunter/imprint/internal/release"
)

func TestInvokedNameIsIstaryoOnlyThroughItsAlias(t *testing.T) {
	for arg0, want := range map[string]string{
		"istaryo":                         "istaryo",
		"/usr/local/bin/istaryo":          "istaryo",
		`C:\Users\me\bin\ISTARYO.EXE`:     "istaryo",
		"istaryo.exe":                     "istaryo",
		"imprint":                         "imprint",
		"/home/me/.local/bin/imprint":     "imprint",
		`C:\Programs\Imprint\bin\imprint`: "imprint",
		// A checkout's and a container's builds keep imprint's name.
		"bin/imprint-linux-amd64": "imprint",
		"build/imprint":           "imprint",
		"istaryo-dev":             "imprint",
	} {
		if got := InvokedName(arg0); got != want {
			t.Errorf("InvokedName(%q) = %q, want %q", arg0, got, want)
		}
	}
}

// An older release's macOS update reads "imprint <tag>" from bin/imprint, and
// this one accepts the line under either name.
func TestVersionTagReadsEitherCommandName(t *testing.T) {
	for line, want := range map[string]string{
		"imprint v0.74.0\n": "v0.74.0",
		"istaryo v0.75.0":   "v0.75.0",
		"v0.75.0":           "v0.75.0",
		"imprintv1":         "imprintv1",
	} {
		if got := versionTag(line); got != want {
			t.Errorf("versionTag(%q) = %q, want %q", line, got, want)
		}
	}
	var log []string
	if err := finishMacPkgUpdate(recordingCommands("istaryo v0.75.0\n", "", &log), "/x/bin/imprint", "v0.75.0", func() {}); err != nil {
		t.Fatal(err)
	}
}

func TestSetupRecordsImprintsBinaryWhenRunAsIstaryo(t *testing.T) {
	bin := filepath.Join(t.TempDir(), "bin")
	os.MkdirAll(bin, 0o755)
	imprint, istaryo := filepath.Join(bin, "imprint.exe"), filepath.Join(bin, "istaryo.exe")
	if got := canonicalBinary(istaryo); got != istaryo {
		t.Fatalf("without imprint beside it the alias stays itself: %s", got)
	}
	os.WriteFile(imprint, []byte("binary"), 0o755)
	os.WriteFile(istaryo, []byte("binary"), 0o755)
	if got := canonicalBinary(istaryo); got != imprint {
		t.Fatalf("canonicalBinary(istaryo) = %s, want %s", got, imprint)
	}
	if got := canonicalBinary(imprint); got != imprint {
		t.Fatalf("canonicalBinary(imprint) = %s", got)
	}
	// The shell alias for istaryo runs the alias's file when the release has one.
	if got := aliasBinary(imprint); got != istaryo {
		t.Fatalf("aliasBinary(imprint) = %s, want %s", got, istaryo)
	}
	checkout := filepath.Join(bin, "imprint-linux-amd64")
	if got := aliasBinary(checkout); got != checkout {
		t.Fatalf("a checkout's binary has no alias file: %s", got)
	}
}

func TestEnsureAliasBinaryLinksOnUnixCopiesOnWindowsAndKeepsWhatIsThere(t *testing.T) {
	dir := t.TempDir()
	bin := filepath.Join(dir, "imprint")
	os.WriteFile(bin, []byte("unix binary"), 0o755)
	if err := ensureAliasBinary(bin, "linux"); err != nil {
		t.Skipf("symlink unavailable: %v", err)
	}
	if target, err := os.Readlink(filepath.Join(dir, "istaryo")); err != nil || target != "imprint" {
		t.Fatalf("istaryo -> %q (%v), want the relative link the archives carry", target, err)
	}
	if err := ensureAliasBinary(bin, "linux"); err != nil {
		t.Fatal("a second run must keep the link:", err)
	}

	exe := filepath.Join(dir, "imprint.exe")
	os.WriteFile(exe, []byte("windows binary"), 0o755)
	if err := ensureAliasBinary(exe, "windows"); err != nil {
		t.Fatal(err)
	}
	copied, _ := os.ReadFile(filepath.Join(dir, "istaryo.exe"))
	if !bytes.Equal(copied, []byte("windows binary")) {
		t.Fatalf("istaryo.exe = %q, want a copy of imprint.exe", copied)
	}
	os.WriteFile(exe, []byte("next release"), 0o755)
	if err := ensureAliasBinary(exe, "windows"); err != nil {
		t.Fatal(err)
	}
	if kept, _ := os.ReadFile(filepath.Join(dir, "istaryo.exe")); !bytes.Equal(kept, []byte("windows binary")) {
		t.Fatal("an istaryo.exe the release shipped must stay as it is")
	}
}

func TestIstaryoJoinsImprintsLinkAndLeavesOtherCommandsAlone(t *testing.T) {
	root := t.TempDir()
	bin := filepath.Join(root, "install", "bin", "imprint")
	os.MkdirAll(filepath.Dir(bin), 0o755)
	os.WriteFile(bin, []byte("binary"), 0o755)
	dir := filepath.Join(root, ".local", "bin")
	os.MkdirAll(dir, 0o755)
	alias := filepath.Join(dir, "istaryo")

	if state, err := linkAliasCommand(dir, bin); err != nil || state != aliasAbsent {
		t.Fatalf("without imprint's link: %v %v", state, err)
	}
	if _, err := os.Lstat(alias); !os.IsNotExist(err) {
		t.Fatal("istaryo linked where install.sh linked no imprint")
	}
	if err := os.Symlink(bin, filepath.Join(dir, "imprint")); err != nil {
		t.Skipf("symlink unavailable: %v", err)
	}
	if state, err := linkAliasCommand(dir, bin); err != nil || state != aliasLinked {
		t.Fatalf("first link: %v %v", state, err)
	}
	if !sameFile(alias, bin) {
		t.Fatal("istaryo does not run imprint's binary")
	}
	if state, err := linkAliasCommand(dir, bin); err != nil || state != aliasPresent {
		t.Fatalf("second run: %v %v", state, err)
	}

	// A link an Imprint that moved left behind is repointed.
	os.Remove(alias)
	os.Symlink(filepath.Join(root, "old", "bin", "imprint"), alias)
	if state, err := linkAliasCommand(dir, bin); err != nil || state != aliasLinked || !sameFile(alias, bin) {
		t.Fatalf("dangling Imprint link: %v %v", state, err)
	}

	// In a WSL home, a Windows installation's bridge istaryo, written while
	// imprint ran that installation too, follows imprint to this one.
	os.Remove(alias)
	os.WriteFile(alias, []byte("#!/bin/sh\n"+wslBridgeMarker+" (istaryo).\nexec python bridge\n"), 0o755)
	if state, err := linkAliasCommand(dir, bin); err != nil || state != aliasLinked || !sameFile(alias, bin) {
		t.Fatalf("a Windows installation's WSL bridge: %v %v", state, err)
	}

	// Someone else's istaryo, a file or a working link, keeps its place: a
	// copy of an imprint binary too, which carries the bridge's marker among
	// its strings without being a bridge.
	other := filepath.Join(root, "other", "istaryo")
	os.MkdirAll(filepath.Dir(other), 0o755)
	os.WriteFile(other, []byte("not imprint"), 0o755)
	for _, place := range []func() error{
		func() error { return os.WriteFile(alias, []byte("#!/bin/sh\necho mine\n"), 0o755) },
		func() error { return os.Symlink(other, alias) },
		func() error {
			return os.WriteFile(alias, []byte("\x7fELF\x02\x01binary "+wslBridgeMarker+" (istaryo).\n strings"), 0o755)
		},
	} {
		os.Remove(alias)
		if err := place(); err != nil {
			t.Fatal(err)
		}
		before, _ := os.Readlink(alias)
		if state, err := linkAliasCommand(dir, bin); err != nil || state != aliasForeign {
			t.Fatalf("foreign istaryo: %v %v", state, err)
		}
		if after, _ := os.Readlink(alias); after != before || sameFile(alias, bin) {
			t.Fatal("replaced someone else's istaryo")
		}
	}

	// imprint linked to another installation leaves istaryo to that one.
	os.Remove(alias)
	elsewhere := filepath.Join(root, "elsewhere", "imprint")
	os.MkdirAll(filepath.Dir(elsewhere), 0o755)
	os.WriteFile(elsewhere, []byte("binary"), 0o755)
	os.Remove(filepath.Join(dir, "imprint"))
	os.Symlink(elsewhere, filepath.Join(dir, "imprint"))
	if state, err := linkAliasCommand(dir, bin); err != nil || state != aliasAbsent {
		t.Fatalf("imprint of another installation: %v %v", state, err)
	}
}

// Setup writes a shell alias for each name, and uninstall removes both.
func TestShellAliasesForBothNamesLeaveWithUninstall(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("Windows writes the aliases into a PowerShell profile")
	}
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("SHELL", "/bin/bash")
	project := filepath.Join(home, ".local", "share", "imprint")
	bin := filepath.Join(project, "bin")
	rc := filepath.Join(home, ".bashrc")
	os.WriteFile(rc, []byte("keep-before\n"), 0o644)
	for i := 0; i < 2; i++ {
		setupShellAlias(LegacyCommandName, filepath.Join(bin, "imprint"))
		setupShellAlias(CommandName, filepath.Join(bin, "istaryo"))
	}
	content, _ := os.ReadFile(rc)
	for _, line := range []string{
		"# imprint CLI alias\nalias imprint=\"" + filepath.Join(bin, "imprint") + "\"\n",
		"# istaryo CLI alias\nalias istaryo=\"" + filepath.Join(bin, "istaryo") + "\"\n",
	} {
		if strings.Count(string(content), line) != 1 {
			t.Fatalf("want one %q in:\n%s", line, content)
		}
	}
	if err := removeManagedAlias(rc, project); err != nil {
		t.Fatal(err)
	}
	if content, _ := os.ReadFile(rc); strings.TrimSpace(string(content)) != "keep-before" {
		t.Fatalf("aliases left after uninstall:\n%s", content)
	}
}

// An archive update moves bin/ aside, unpacks the release and copies it over
// the installation, as releases before the istaryo command do too: the
// alias arrives with the archive, and from an archive without it (an older
// release) the updater adds it.
func TestTheIstaryoCommandSurvivesAnArchiveUpdate(t *testing.T) {
	skip := []string{"data", ".venv", "python", ".uv-cache"}
	update := func(t *testing.T, install, archive, goos string) {
		t.Helper()
		moveBinariesAside(filepath.Join(install, "bin"))
		tmp := t.TempDir()
		if err := extractArchive(archive, tmp); err != nil {
			t.Fatal(err)
		}
		if err := overlayCopy(filepath.Join(tmp, "release"), install, skip); err != nil {
			t.Fatal(err)
		}
		bin := filepath.Join(install, "bin", "imprint"+map[string]string{"windows": ".exe"}[goos])
		if err := ensureAliasBinary(bin, goos); err != nil {
			t.Fatal(err)
		}
	}

	t.Run("tar.gz link", func(t *testing.T) {
		if release.ArchiveIsZip() {
			t.Skip("this platform's updater unpacks only zip archives")
		}
		install := t.TempDir()
		os.MkdirAll(filepath.Join(install, "bin"), 0o755)
		os.WriteFile(filepath.Join(install, "bin", "imprint"), []byte("old"), 0o755)
		if err := os.Symlink("imprint", filepath.Join(install, "bin", "istaryo")); err != nil {
			t.Skipf("symlink unavailable: %v", err)
		}
		var archive bytes.Buffer
		gz := gzip.NewWriter(&archive)
		tw := tar.NewWriter(gz)
		tw.WriteHeader(&tar.Header{Name: "release/bin/imprint", Mode: 0o755, Size: 3, Typeflag: tar.TypeReg})
		tw.Write([]byte("new"))
		tw.WriteHeader(&tar.Header{Name: "release/bin/istaryo", Linkname: "imprint", Mode: 0o777, Typeflag: tar.TypeSymlink})
		tw.Close()
		gz.Close()
		path := filepath.Join(t.TempDir(), "imprint-linux-amd64.tar.gz")
		os.WriteFile(path, archive.Bytes(), 0o644)

		update(t, install, path, "linux")
		alias := filepath.Join(install, "bin", "istaryo")
		if target, err := os.Readlink(alias); err != nil || target != "imprint" {
			t.Fatalf("istaryo -> %q (%v)", target, err)
		}
		if body, _ := os.ReadFile(alias); string(body) != "new" {
			t.Fatalf("istaryo runs %q, want the new binary", body)
		}
	})

	zipped := func(t *testing.T, files map[string]string) string {
		var archive bytes.Buffer
		zw := zip.NewWriter(&archive)
		for name, body := range files {
			w, _ := zw.Create(name)
			w.Write([]byte(body))
		}
		zw.Close()
		path := filepath.Join(t.TempDir(), "imprint-windows-amd64.zip")
		os.WriteFile(path, archive.Bytes(), 0o644)
		return path
	}
	for name, files := range map[string]map[string]string{
		"zip copy":                {"release/bin/imprint.exe": "new", "release/bin/istaryo.exe": "new"},
		"zip of an older release": {"release/bin/imprint.exe": "new"},
	} {
		t.Run(name, func(t *testing.T) {
			install := t.TempDir()
			os.MkdirAll(filepath.Join(install, "bin"), 0o755)
			for _, file := range []string{"imprint.exe", "istaryo.exe"} {
				os.WriteFile(filepath.Join(install, "bin", file), []byte("old"), 0o755)
			}
			update(t, install, zipped(t, files), "windows")
			if body, _ := os.ReadFile(filepath.Join(install, "bin", "istaryo.exe")); string(body) != "new" {
				t.Fatalf("istaryo.exe = %q, want the new imprint.exe", body)
			}
			if body, _ := os.ReadFile(filepath.Join(install, "bin", "istaryo.exe.prev")); string(body) != "old" {
				t.Fatalf("istaryo.exe.prev = %q, want the previous one kept for a rollback", body)
			}
		})
	}
}
