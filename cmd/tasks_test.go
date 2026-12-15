package cmd

import (
	"os"
	"path/filepath"
	"testing"
)

// Deleting a workspace removes its facts, its Board and its Artifacts with
// their -wal and -shm files and the Artifacts' files, and leaves other
// workspaces' stores alone.
func TestRemoveWorkspaceDatabasesTakesOnlyThatWorkspace(t *testing.T) {
	dir := t.TempDir()
	mine := []string{"imprint_graph_work.sqlite3", "tasks_work.sqlite3", "notes_work.sqlite3",
		"tasks_work.sqlite3-wal", "tasks_work.sqlite3-shm", "artifacts_work.sqlite3", "artifacts_work.sqlite3-wal",
		"person_notes_work.sqlite3", "person_notes_work.sqlite3-wal",
		filepath.Join("artifacts", "work", "ab", "abcd")}
	theirs := []string{"imprint_graph.sqlite3", "tasks.sqlite3", "notes.sqlite3", "tasks_workshop.sqlite3",
		"artifacts.sqlite3", "person_notes.sqlite3", filepath.Join("artifacts", "default", "ab", "abcd"),
		filepath.Join("artifacts", "workshop", "ab", "abcd")}
	for _, name := range append(append([]string{}, mine...), theirs...) {
		if err := os.MkdirAll(filepath.Dir(filepath.Join(dir, name)), 0o700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, name), []byte("x"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	removeWorkspaceDatabases(dir, "work")
	for _, name := range mine {
		if _, err := os.Stat(filepath.Join(dir, name)); !os.IsNotExist(err) {
			t.Errorf("%s was not removed", name)
		}
	}
	for _, name := range theirs {
		if _, err := os.Stat(filepath.Join(dir, name)); err != nil {
			t.Errorf("%s was removed: %v", name, err)
		}
	}
	if _, err := os.Stat(filepath.Join(dir, "artifacts", "work")); !os.IsNotExist(err) {
		t.Errorf("the workspace's Artifact files folder was not removed")
	}
	if got := workspaceDatabases("default"); got[1] != "tasks.sqlite3" || got[2] != "notes.sqlite3" ||
		got[3] != "artifacts.sqlite3" || got[4] != "person_notes.sqlite3" {
		t.Errorf("the default workspace's stores are %q", got)
	}
}
