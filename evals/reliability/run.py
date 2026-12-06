"""Run reliability experiments and write results.json.

    python -m evals.reliability.run                 # every experiment
    python -m evals.reliability.run exp1 exp4       # chosen ones; merged into an existing results.json
    python -m evals.reliability.run --out PATH ...

Run from the repository root with the repository's venv Python. Every Imprint
process gets its own data dir under REL_ROOT (default: ~/.cache/imprint-eval/rel/, real disk)
and a Qdrant port in 17700-17799; nothing touches the user's install. Each sandbox's Qdrant
storage is deleted when its experiment ends.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.reliability.common import ROOT, WORKTREE, own_qdrants  # noqa: E402
from evals.reliability.experiments import EXPERIMENTS  # noqa: E402


def _commit() -> str:
    """The code the run measured: HEAD, marked when the tree had changes."""
    def git(*args):
        return subprocess.run(['git', *args], cwd=WORKTREE, capture_output=True, text=True).stdout.strip()
    head = git('rev-parse', '--short=8', 'HEAD') or 'unknown'
    return head + ('+changes' if git('status', '--porcelain', '--untracked-files=no') else '')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('names', nargs='*', help=f'experiments to run (default: all): {", ".join(EXPERIMENTS)}')
    parser.add_argument('--out', default=str(Path(__file__).with_name('results.json')))
    args = parser.parse_args(argv)
    names = args.names or list(EXPERIMENTS)
    unknown = [n for n in names if n not in EXPERIMENTS]
    if unknown:
        parser.error(f'unknown experiments: {unknown}')
    out = Path(args.out)
    results = json.loads(out.read_text()) if out.exists() else {}
    for name in names:
        print(f'{time.strftime("%H:%M:%S")} running {name} ...', file=sys.stderr, flush=True)
        started = time.time()
        load_before = [round(x, 1) for x in os.getloadavg()]
        try:
            res = EXPERIMENTS[name]()
        except Exception:
            res = {'name': name, 'verdict': 'ERROR', 'error': traceback.format_exc()}
        res['wall_seconds'] = round(time.time() - started, 1)
        # Timings depend on what else the machine runs: record its load around the run.
        res['loadavg_before_after'] = [load_before, [round(x, 1) for x in os.getloadavg()]]
        res['ran_at'] = dt.datetime.now().isoformat(timespec='seconds')
        res['commit'] = _commit()
        results[name] = res
        out.write_text(json.dumps(results, indent=2, default=str))
        print(f'{time.strftime("%H:%M:%S")} {name}: {res.get("verdict")} ({res["wall_seconds"]}s)', file=sys.stderr, flush=True)
    left = own_qdrants(ROOT)
    if left:
        print(f'WARNING: Qdrant processes left under {ROOT}: {left}', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
