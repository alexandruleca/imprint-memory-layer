'use strict';

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');

// The service exits with this status when asked to restart (`imprint ui
// restart`, or `imprint update` once a release is installed). Starting it again
// serves the installed code under the same owner (ADR 0050). EX_TEMPFAIL.
const RESTART_EXIT_CODE = 75;

class DesktopService {
  constructor({ python, projectDir, dataDir, port, secret, spawnProcess = spawn }) {
    Object.assign(this, { python, projectDir, dataDir, port, spawnProcess });
    // The desktop app holds the person-acting secret (ADR 0320); never on HTTP.
    this.secret = secret || crypto.randomBytes(32).toString('base64url');
    this.logPath = path.join(dataDir, 'imprint_ui.log');
    this.proc = null;
    this.failure = null;
    this.stopping = false;
  }

  runtimeBusy() {
    if (process.platform !== 'win32') return false;
    // HoldRuntime uses LockFileEx over the whole file, writes the holder and
    // leaves an empty file on release. Existence alone says nothing (ADR 0084).
    try { fs.readFileSync(path.join(this.dataDir, 'runtime.lock')); }
    catch (err) { return err.code === 'EBUSY'; }
    return false;
  }

  start(onFailure) {
    if (this.stopping) return;
    if (this.runtimeBusy()) {
      this.waiting = setTimeout(() => {
        this.waiting = null;
        try { this.start(onFailure); } catch (err) { onFailure(err.message); }
      }, 250);
      return;
    }
    fs.mkdirSync(this.dataDir, { recursive: true });
    const log = fs.openSync(this.logPath, 'a', 0o600);
    const secretFile = path.join(this.dataDir, `dashboard-secret.${process.pid}.${Date.now()}`);
    fs.writeFileSync(secretFile, this.secret, { mode: 0o600 });
    try {
      fs.writeSync(log, `\n--- Istaryo desktop start @ ${new Date().toISOString()} ---\n`);
      this.proc = this.spawnProcess(
        this.python,
        ['-P', '-m', 'imprint.desktop_server', '--port', String(this.port)],
        {
          cwd: this.projectDir,
          env: {
            ...process.env,
            PYTHONPATH: this.projectDir,
            IMPRINT_DATA_DIR: this.dataDir,
            // Path only: the secret never sits in the child's environment (ADR 0320 / T-qr0ww).
            IMPRINT_DASHBOARD_SECRET_FILE: secretFile,
          },
          windowsHide: true,
          detached: false,
          // EOF is the cross-platform shutdown signal. Keep the pipe open
          // for the app's lifetime, and retain diagnostics outside a console.
          stdio: ['pipe', log, log],
        },
      );
    } finally {
      fs.closeSync(log);
    }
    const failed = message => {
      if (this.stopping || this.failure) return;
      this.failure = message;
      onFailure(message);
    };
    // Closing an already-exited child's pipe can raise EPIPE.
    this.proc.stdin.on('error', () => {});
    this.closed = new Promise(resolve => {
      const proc = this.proc;
      const finish = (restart, message) => {
        if (this.proc !== proc) return;
        this.proc = null;
        // The child normally consumes this on startup, unless setup stopped it.
        try { fs.unlinkSync(secretFile); } catch (err) {
          if (err.code !== 'ENOENT') console.warn('Cannot remove the dashboard secret file:', err.code);
        }
        // Setup may have stopped a child before it could register, including
        // one waiting for the lock in wait_for_runtime. That exit is not 75.
        if (!this.stopping && (restart || this.runtimeBusy())) {
          try { this.start(onFailure); } catch (err) { failed(err.message); }
        } else failed(message);
        resolve();
      };
      proc.once('error', err => finish(false, err.message));
      proc.once('exit', (code, signal) =>
        finish(code === RESTART_EXIT_CODE, `Local service stopped (${signal || `exit ${code}`}).`));
    });
  }

  async stop() {
    this.stopping = true;
    clearTimeout(this.waiting);
    if (!this.proc) return;
    this.proc.stdin.end();
    let timer;
    await Promise.race([
      this.closed,
      new Promise(resolve => {
        timer = setTimeout(() => {
          // The Python parent watcher normally enforces its own 10s bound.
          // Avoid process-tree kills: Qdrant may serve other Imprint clients.
          this.proc.kill();
          resolve();
        }, 12000);
      }),
    ]);
    clearTimeout(timer);
  }
}

module.exports = { DesktopService, RESTART_EXIT_CODE };
