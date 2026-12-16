package cmd

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/queuelock"
)

func TestQueuedCommandOptions(t *testing.T) {
	commands := map[string]func([]string){"learn": Learn, "ingest": Ingest, "refresh": Refresh, "retag": Retag, "scrub": Scrub, "upkeep": Upkeep, "ingest-url": IngestURL, "refresh-urls": RefreshURLs}
	if name := os.Getenv("TEST_ISTARYO_QUEUE_COMMAND"); name != "" {
		commands[name](os.Args[3:])
		return
	}
	dir := t.TempDir()
	t.Setenv("IMPRINT_DATA_DIR", dir)
	t.Setenv("HOME", dir)
	t.Setenv("USERPROFILE", dir)
	run := func(name, arg string) {
		t.Helper()
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		proc := exec.CommandContext(ctx, os.Args[0], "-test.run=^TestQueuedCommandOptions$", "--", arg)
		proc.Dir = dir
		proc.Env = append(os.Environ(), "TEST_ISTARYO_QUEUE_COMMAND="+name)
		out, err := proc.CombinedOutput()
		if arg == "--typo" {
			if err == nil || !strings.Contains(string(out), arg) {
				t.Errorf("%s %s: %v %s", name, arg, err, out)
			}
		} else if err != nil || !strings.Contains(string(out), "Usage: istaryo "+name) {
			t.Errorf("%s %s: %v %s", name, arg, err, out)
		}
	}
	for name := range commands {
		for _, arg := range []string{"-h", "--help", "--typo"} {
			run(name, arg)
		}
	}
	if _, err := os.Stat(filepath.Join(dir, "queue.lock")); !os.IsNotExist(err) {
		t.Fatalf("opened lock: %v", err)
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("unexpected job: %s", r.URL)
		fmt.Fprint(w, "{}")
	}))
	defer server.Close()
	state, _ := json.Marshal(uiState{PID: os.Getpid(), Port: server.Listener.Addr().(*net.TCPAddr).Port})
	if err := os.WriteFile(uiStateFile(dir), state, 0600); err != nil {
		t.Fatal(err)
	}
	lock, err := queuelock.TryAcquire(dir, "test")
	if err != nil {
		t.Fatal(err)
	}
	defer lock.Release()
	for _, arg := range []string{"-h", "--help", "--typo"} {
		run("learn", arg)
	}
}

func TestQueuedCommandKeepsArgumentsForItsWorker(t *testing.T) {
	for name, args := range map[string][]string{
		"learn":        {"--desktop", "--watch", "--interval", "30", "--path", "work files", "--path", "reports"},
		"ingest":       {"docs", "--force", "--batch-size", "3"},
		"refresh":      {"--batch-size", "4", "docs"},
		"ingest-url":   {"https://example.test/a?b=c", "--follow", "--from-file", "urls.txt", "--follow-depth", "2"},
		"refresh-urls": {"--project", "shop"},
		"retag":        {"--project", "docs", "--workspace", "home", "--pending"},
		"scrub":        {"--workspace", "shop", "--apply"},
		"upkeep":       {"--dry-run"},
	} {
		got, err := queuedCommands[name].parse(args)
		if err != nil || !slices.Equal(got, args) {
			t.Errorf("%s: got %q %v, want %q", name, got, err, args)
		}
	}
	for _, args := range [][]string{{"--path"}, {"--interval=oops"}, {"--path", "--wrong"}, {"--desktop=true"}} {
		if _, err := queuedCommands["learn"].parse(args); err == nil {
			t.Errorf("accepted %q", args)
		}
	}
}
