package cmd

import (
	"os"
	"path/filepath"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/runner"
)

// Tasks shows and changes the workspace's Board of Tasks (ADRs 0208-0216),
// implemented by imprint.cli_tasks: `imprint tasks --help` lists the commands.
func Tasks(args []string) {
	projectDir := platform.FindProjectDir()
	venvPython := platform.VenvPython(projectDir)
	if !platform.FileExists(venvPython) {
		output.Fail("Python venv not found — run 'istaryo setup' first")
	}
	child := runner.Python(venvPython, append([]string{"-m", "imprint.cli_tasks"}, args...),
		"PYTHONPATH="+projectDir, "IMPRINT_DATA_DIR="+platform.DataDir(projectDir))
	child.Stdout, child.Stderr, child.Stdin = os.Stdout, os.Stderr, os.Stdin
	if err := child.Run(); err != nil {
		if exit, ok := err.(interface{ ExitCode() int }); ok && exit.ExitCode() > 0 {
			os.Exit(exit.ExitCode())
		}
		output.Fail("istaryo tasks failed: " + err.Error())
	}
}

// workspaceDatabases are a workspace's SQLite stores: its facts (the
// imprint graph), its Board of Tasks, its journal of stored notes (ADR
// 0399), its Artifacts (ADR 0406) and the person's Notes. Python names them
// in imprint/config.py (graph_db_path, tasks_db_path, notes_db_path,
// artifacts_db_path, person_notes_db_path).
func workspaceDatabases(workspace string) []string {
	if workspace == "default" {
		return []string{"imprint_graph.sqlite3", "tasks.sqlite3", "notes.sqlite3", "artifacts.sqlite3", "person_notes.sqlite3"}
	}
	return []string{
		"imprint_graph_" + workspace + ".sqlite3",
		"tasks_" + workspace + ".sqlite3",
		"notes_" + workspace + ".sqlite3",
		"artifacts_" + workspace + ".sqlite3",
		"person_notes_" + workspace + ".sqlite3",
	}
}

// workspaceFolders are a workspace's folders in the data folder: its
// Artifacts' files (imprint/config.py artifacts_files_dir).
func workspaceFolders(workspace string) []string {
	return []string{filepath.Join("artifacts", workspace)}
}

// removeWorkspaceDatabases deletes a workspace's SQLite stores with their
// -shm and -wal files, and its folders, saying what it removed and what it
// could not. It reports whether every store is gone.
func removeWorkspaceDatabases(dataDir, workspace string) bool {
	gone := true
	for _, dbBase := range workspaceDatabases(workspace) {
		for _, suffix := range []string{"", "-shm", "-wal"} {
			path := filepath.Join(dataDir, dbBase+suffix)
			if !platform.FileExists(path) {
				continue
			}
			if err := os.Remove(path); err != nil {
				gone = false
				output.Warn("failed to remove " + filepath.Base(path) + ": " + err.Error())
			} else {
				output.Success("removed " + filepath.Base(path))
			}
		}
	}
	for _, folder := range workspaceFolders(workspace) {
		path := filepath.Join(dataDir, folder)
		if !platform.DirExists(path) {
			continue
		}
		if err := os.RemoveAll(path); err != nil {
			output.Warn("failed to remove " + filepath.ToSlash(folder) + ": " + err.Error())
		} else {
			output.Success("removed " + filepath.ToSlash(folder))
		}
	}
	return gone
}
