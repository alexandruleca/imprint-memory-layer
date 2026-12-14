//go:build darwin

package cmd

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
)

// launcherApp is the app a CLI install gets, where Spotlight and Launchpad
// find it. The macOS package installs /Applications/Istaryo.app instead.
func launcherApp() string {
	return filepath.Join(platform.HomeDir(), "Applications", macAppName)
}

// legacyLauncherApp is the app setup wrote for a CLI install before the
// rename to Istaryo.
func legacyLauncherApp() string {
	return filepath.Join(platform.HomeDir(), "Applications", legacyMacAppName)
}

// launcherScript is the app's executable. The marker names the installation
// it belongs to, so uninstall removes only its own.
func launcherScript(project, bin string) string {
	return "#!/bin/sh\n" +
		"# Written by imprint setup: open the Istaryo dashboard, starting Istaryo if it is not running.\n" +
		launcherMarker + project + "\n" +
		"exec '" + bin + "' ui open >/dev/null 2>&1\n"
}

// launcherPlist describes a background app: running the launcher shows no
// Dock icon of its own; the desktop app it opens decides that.
func launcherPlist() string {
	return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>Istaryo</string>
    <key>CFBundleDisplayName</key>
    <string>Istaryo</string>
    <key>CFBundleIdentifier</key>
    <string>com.alexandruleca.imprint.launcher</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleExecutable</key>
    <string>imprint-open</string>
    <key>CFBundleIconFile</key>
    <string>imprint</string>
    <key>LSApplicationCategoryType</key>
    <string>public.app-category.developer-tools</string>
    <key>LSUIElement</key>
    <true/>
</dict>
</plist>
`
}

// installLauncher writes ~/Applications/Istaryo.app for a CLI install, and
// then removes the Imprint.app it wrote before the rename.
func installLauncher(project, bin string) {
	if strings.Contains(project, ".app/Contents/") {
		// The package's /Applications/Istaryo.app already opens Istaryo.
		return
	}
	if launcherPathUnsafe(project, bin) {
		output.Warn("No Istaryo app in ~/Applications: the install path has characters a launcher cannot quote. Open Istaryo with: istaryo ui open")
		return
	}
	if writeLauncherApp(project, bin) {
		retireLegacyLauncherApp(project)
	}
}

// writeLauncherApp writes the app unless it is current or not setup's, and
// reports whether this installation's app is in place.
func writeLauncherApp(project, bin string) bool {
	app := launcherApp()
	executable := filepath.Join(app, "Contents", "MacOS", "imprint-open")
	script := launcherScript(project, bin)
	current, err := os.ReadFile(executable)
	if err == nil && string(current) == script {
		output.Skip("Istaryo app in ~/Applications")
		return true
	}
	if (err == nil && !strings.Contains(string(current), "\n"+launcherMarker)) || (os.IsNotExist(err) && platform.DirExists(app)) {
		output.Warn("Left " + app + " alone: it was not made by istaryo setup. Open Istaryo with: istaryo ui open")
		return false
	}
	err = os.MkdirAll(filepath.Join(app, "Contents", "Resources"), 0755)
	if err == nil {
		err = os.MkdirAll(filepath.Dir(executable), 0755)
	}
	if err == nil {
		err = os.WriteFile(filepath.Join(app, "Contents", "Info.plist"), []byte(launcherPlist()), 0644)
	}
	if err == nil {
		err = os.WriteFile(executable, []byte(script), 0755)
	}
	if err != nil {
		output.Warn("Could not add the Istaryo app to ~/Applications: " + err.Error())
		return false
	}
	renderLauncherIcon(filepath.Join(app, "Contents", "Resources", "imprint.icns"))
	// Spotlight finds the app on its own; registering makes it searchable at once.
	_ = exec.Command(lsregister, "-f", app).Run()
	output.Success("Istaryo app in ~/Applications: find it in Spotlight or Launchpad")
	return true
}

const lsregister = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"

// retireLegacyLauncherApp removes the ~/Applications/Imprint.app that setup
// wrote for this installation before the rename, once Istaryo.app replaces it.
func retireLegacyLauncherApp(project string) {
	app := legacyLauncherApp()
	removed, err := removeLauncherApp(app, project)
	if err != nil {
		output.Warn("Could not remove " + app + ", which Istaryo.app replaces: " + err.Error())
		return
	}
	if removed {
		_ = exec.Command(lsregister, "-u", app).Run()
		output.Success("Removed " + app + ": Istaryo.app replaces it")
	}
}

// retirePackageAppLink removes /Applications/Imprint.app once it is only the
// link an update from a release before the rename left (ADR 0434): no
// process runs from it, and no client registration, hook or shell alias
// still names it.
func retirePackageAppLink() {
	applications := "/Applications"
	inUse := func(link string) bool { return runsFrom(link) || namedInFiles(link, clientFiles()) }
	removed, err := retireLegacyAppLink(applications, inUse)
	if err != nil {
		output.Warn("Could not remove " + filepath.Join(applications, legacyMacAppName) + ", the link an update left to Istaryo.app: " + err.Error())
		return
	}
	if removed {
		output.Success("Removed " + filepath.Join(applications, legacyMacAppName) + ": Istaryo.app replaces it")
	}
}

// clientFiles are the files setup writes the runtime's paths into: every
// client's registry and hooks, and the shell's rc file with the aliases.
func clientFiles() []string {
	all, _ := selectClients("all")
	var files []string
	for _, r := range registrationsOf(all) {
		files = append(files, r.registry, r.hooks)
	}
	if _, rc := platform.DetectShell(); rc != "" {
		files = append(files, rc)
	}
	return files
}

// renderLauncherIcon turns the logo into the app icon with tools macOS ships;
// without them the app keeps the generic icon.
func renderLauncherIcon(icns string) {
	work, err := os.MkdirTemp("", "imprint-icon-")
	if err != nil {
		return
	}
	defer os.RemoveAll(work)
	svg := filepath.Join(work, "imprint.svg")
	if os.WriteFile(svg, launcherIcon, 0644) != nil {
		return
	}
	if exec.Command("qlmanage", "-t", "-s", "512", "-o", work, svg).Run() != nil {
		return
	}
	_ = exec.Command("sips", "-s", "format", "icns", svg+".png", "--out", icns).Run()
}

// removeLauncher removes ~/Applications/Istaryo.app, and the Imprint.app of
// a release before the rename, if they belong to project.
func removeLauncher(project string) error {
	for _, app := range []string{launcherApp(), legacyLauncherApp()} {
		if _, err := removeLauncherApp(app, project); err != nil {
			return err
		}
	}
	return nil
}
