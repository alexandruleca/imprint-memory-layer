package cmd

import (
	"os"
	"path/filepath"
	"testing"
)

func TestWipeEverythingRemovesNoteJournalsAndNotes(t *testing.T) {
	dir := t.TempDir()
	names := []string{"notes.sqlite3", "notes.sqlite3-wal", "notes.sqlite3-shm",
		"notes_work.sqlite3", "notes_work.sqlite3-journal", "notes_work.sqlite3-wal",
		"person_notes.sqlite3", "person_notes.sqlite3-journal", "person_notes_work.sqlite3"}
	for _, name := range names {
		if err := os.WriteFile(filepath.Join(dir, name), nil, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	wipeEverything(t.TempDir(), dir, true)
	for _, name := range names {
		if _, err := os.Stat(filepath.Join(dir, name)); !os.IsNotExist(err) {
			t.Errorf("%s was not removed: %v", name, err)
		}
	}
}
