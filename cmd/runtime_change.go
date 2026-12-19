package cmd

import (
	"errors"
	"fmt"
	"runtime"
	"time"

	"github.com/hunter/imprint/internal/output"
	"github.com/hunter/imprint/internal/platform"
	"github.com/hunter/imprint/internal/queuelock"
)

// venvChange is what setup holds while it changes the venv (ADR 0084).
var venvChange struct {
	projectDir string
	locks      []*queuelock.Handle
	freed      bool
	started    float64
}

// holdRuntime takes the queue lock, so running jobs finish first and no job
// or other setup starts meanwhile, and the runtime lock, which the dashboard
// server's launchers wait for before they start it. Changes planned after
// this read the venv as it stays until releaseRuntime.
func holdRuntime(projectDir string) {
	if venvChange.locks != nil {
		return
	}
	dataDir := platform.DataDir(projectDir)
	queue := acquireOrFail(dataDir, "setup")
	runtimeLock, err := queuelock.HoldRuntime(dataDir)
	if err != nil {
		queue.Release()
		output.Fail("Could not take the runtime lock: " + err.Error())
	}
	venvChange.projectDir, venvChange.locks = projectDir, []*queuelock.Handle{runtimeLock, queue}
	venvChange.started = float64(time.Now().UnixNano()) / 1e9
}

// setupStep reports which of setup's steps runs in the progress record
// (ADR 0089). Setup may restart the dashboard server, so the desktop app and
// waiting commands read the record, not the dashboard.
func setupStep(step, of int, phase string) {
	if venvChange.locks == nil {
		return
	}
	_ = queuelock.WriteProgress(platform.DataDir(venvChange.projectDir), queuelock.Progress{
		Command: "setup", Phase: phase, Processed: step - 1, Total: of, Unit: "steps", StartedAt: venvChange.started,
	})
}

// releaseRuntime lets the dashboard server start on the changed venv and
// jobs run again.
func releaseRuntime() {
	if venvChange.locks != nil {
		queuelock.ClearProgress(platform.DataDir(venvChange.projectDir))
	}
	for _, lock := range venvChange.locks {
		lock.Release()
	}
	venvChange.projectDir, venvChange.locks, venvChange.freed = "", nil, false
}

// freeRuntime readies the held venv, once, for a change that replaces or
// removes files. On Windows it stops every process running from the runtime:
// Windows refuses to replace a loaded file unless another hard link to it
// remains, and nothing guarantees one. A running dashboard server is
// restarted instead, so its owner keeps it; it loads the venv again once
// releaseRuntime lets it.
func freeRuntime() {
	if venvChange.freed {
		return
	}
	if venvChange.locks == nil {
		panic("setup changed the venv without holding the runtime")
	}
	venvChange.freed = true
	dataDir := platform.DataDir(venvChange.projectDir)
	roots := []string{platform.VenvDir(venvChange.projectDir), platform.UvPythonInstallDir(venvChange.projectDir)}
	var server []int
	if st, ok := readUIState(dataDir); ok && uiHealthy(st.Port) {
		server = withLauncher(st.PID, roots)
	}
	if runtime.GOOS == "windows" {
		output.Info("Stopping Istaryo's processes so their files can be replaced; AI clients reconnect Istaryo afterwards")
		if err := stopOwnedProcesses(roots, "", server...); err != nil {
			output.Fail(err.Error() + " — close them and run setup again")
		}
	}
	if server == nil {
		return
	}
	_, err := requestUIRestart(dataDir)
	var stuck uiNotAnsweringError
	switch {
	case errors.Is(err, errNoUIServer):
		return
	case errors.As(err, &stuck):
		// It answered a moment ago and still holds the runtime's files, so setup cannot replace them.
		output.Fail(fmt.Sprintf("The dashboard server (pid %d) stopped answering and still holds Istaryo's files — close Istaryo or run `istaryo ui stop`, then run setup again", stuck.pid))
	case err != nil:
		output.Fail(err.Error() + " — close Istaryo and run setup again")
	}
	output.Info("Restarting the dashboard server; it starts again once setup is done")
	if !waitForExit(server, 30*time.Second) {
		output.Fail(fmt.Sprintf("The dashboard server (pid %d) did not exit for its restart — close Istaryo and run setup again", server[0]))
	}
}
