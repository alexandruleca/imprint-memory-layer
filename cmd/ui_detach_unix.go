//go:build !windows

package cmd

import (
	"os"
	"syscall"
)

// detachAttrs returns SysProcAttr so the child process becomes its own
// session leader and survives the CLI exiting.
func detachAttrs() *syscall.SysProcAttr {
	return &syscall.SysProcAttr{Setsid: true}
}

// stopProcess sends SIGTERM so the FastAPI/uvicorn shutdown handlers run.
func stopProcess(pid int) error {
	p, err := os.FindProcess(pid)
	if err != nil {
		return err
	}
	if err := p.Signal(syscall.SIGTERM); err != nil {
		return err
	}
	return nil
}

// killProcess ends a process that ignored SIGTERM.
func killProcess(pid int) error {
	p, err := os.FindProcess(pid)
	if err != nil {
		return err
	}
	return p.Signal(syscall.SIGKILL)
}

// processAlive reports whether a process with this pid runs, as
// internal/queuelock tells; a reused pid makes it a guess.
func processAlive(pid int) bool {
	if pid <= 0 {
		return false // 0 and negative pids name process groups
	}
	err := syscall.Kill(pid, 0)
	return err == nil || err == syscall.EPERM
}
