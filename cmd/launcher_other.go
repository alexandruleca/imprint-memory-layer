//go:build !linux && !darwin

package cmd

// The Windows installer adds Imprint to the Start Menu itself.
func installLauncher(project, bin string) {}

// Only the macOS package leaves a link from before the rename (ADR 0434).
func retirePackageAppLink() {}

func removeLauncher(project string) error { return nil }
