#!/usr/bin/env python3
"""Run the Python test suite in parallel worker processes (ADR 0333).

Every module discovery would load (``tests/test*.py``) goes to one of N workers,
packed by its recorded duration (``scripts/test-durations.json``) so the workers
end together. A worker loads its modules as ``python -m unittest discover -s
tests`` does (the start folder first on ``sys.path``, the repository as the
working directory) and runs them one after another, so a module's tests still
share one process. Each worker's output is printed whole when it ends, folded
into a group on GitHub Actions; the exit status is 1 when any worker failed.
A worker still running after ``--timeout`` seconds prints every thread's stack
and exits. Workers run with the Hugging Face hub offline: a test that would
download a model fails instead of fetching it, on CI and on a machine without it.

    python scripts/run-tests.py [-j N] [-v] [--record] [module ...]
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DURATIONS = ROOT / 'scripts' / 'test-durations.json'
MARK = '@@run-tests '


def default_jobs() -> int:
    try:
        cpus = len(os.sched_getaffinity(0))
    except AttributeError:  # Windows and macOS
        cpus = os.cpu_count() or 1
    return max(1, min(8, cpus))


def modules_in(start: Path) -> list[str]:
    return sorted(path.stem for path in start.glob('test*.py'))


def pack(modules: list[str], durations: dict[str, float], jobs: int) -> list[list[str]]:
    """Longest first into the least loaded worker; a module without a recorded
    duration counts as the median one. Each worker keeps its modules in name order."""
    known = [durations[m] for m in modules if m in durations]
    guess = statistics.median(known) if known else 1.0
    count = max(1, min(jobs, len(modules)))
    loads, groups = [0.0] * count, [[] for _ in range(count)]
    for module in sorted(modules, key=lambda m: (-durations.get(m, guess), m)):
        lightest = loads.index(min(loads))
        loads[lightest] += durations.get(module, guess)
        groups[lightest].append(module)
    return [sorted(group) for group in groups if group]


def work(modules: list[str], start: Path, verbosity: int, timeout: float) -> int:
    """One worker: run ``modules`` in order and report each one's duration."""
    import faulthandler
    if timeout > 0:
        faulthandler.dump_traceback_later(timeout, exit=True)
    # As `python -m unittest discover -s tests` from the repository: the start folder, then the
    # working folder, where this script's own folder would otherwise be.
    sys.path[0:1] = [str(start), os.getcwd()]
    loader = unittest.TestLoader()
    stream = unittest.runner._WritelnDecorator(sys.stderr)
    result = unittest.TextTestResult(stream, True, verbosity)
    durations: dict[str, float] = {}
    began = time.perf_counter()
    result.startTestRun()
    try:
        for name in modules:
            clock = time.perf_counter()
            loader.loadTestsFromName(name)(result)
            durations[name] = round(time.perf_counter() - clock, 2)
    finally:
        result.stopTestRun()
    taken = time.perf_counter() - began
    result.printErrors()
    stream.writeln(result.separator2)
    stream.writeln(f'Ran {result.testsRun} tests in {taken:.3f}s')
    stream.writeln()
    problems = [f'{kind}={len(found)}' for kind, found in (('failures', result.failures), ('errors', result.errors),
                                                          ('unexpected successes', result.unexpectedSuccesses)) if found]
    details = problems + ([f'skipped={len(result.skipped)}'] if result.skipped else [])
    stream.writeln(('FAILED' if problems else 'OK') + (f" ({', '.join(details)})" if details else ''))
    stream.flush()
    reasons: dict[str, int] = {}
    for _, reason in result.skipped:
        reasons[reason] = reasons.get(reason, 0) + 1
    print(MARK + json.dumps({'durations': durations, 'ran': result.testsRun, 'failures': len(result.failures),
                             'errors': len(result.errors), 'skipped': len(result.skipped), 'reasons': reasons}),
          flush=True)
    return 0 if result.wasSuccessful() else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('modules', nargs='*', help='test modules to run (default: every tests/test*.py)')
    parser.add_argument('-j', '--jobs', type=int, default=default_jobs(), help='worker processes (default: CPUs, at most 8)')
    parser.add_argument('-v', '--verbose', action='store_true', help='name each test as it runs')
    parser.add_argument('--start-dir', default='tests', help='folder of test modules (default: tests)')
    parser.add_argument('--timeout', type=float, default=45 * 60, help='seconds before a worker dumps its stacks and exits (0: none)')
    parser.add_argument('--record', action='store_true', help=f'write the measured durations to {DURATIONS.relative_to(ROOT)}')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    start = (ROOT / args.start_dir).resolve()
    verbosity = 2 if args.verbose else 1
    if args.worker:
        return work(args.modules, start, verbosity, args.timeout)

    # Workers write UTF-8; a console that cannot show a character gets an escape, not a crash.
    sys.stdout.reconfigure(errors='backslashreplace')
    modules = args.modules or modules_in(start)
    try:
        recorded = json.loads(DURATIONS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        recorded = {}
    groups = pack(modules, recorded, args.jobs)
    github = os.environ.get('GITHUB_ACTIONS') == 'true'
    began = time.monotonic()
    running = []
    with tempfile.TemporaryDirectory(prefix='run-tests-') as logs:
        for index, group in enumerate(groups):
            log = open(Path(logs) / f'worker{index}.log', 'w+', encoding='utf-8', errors='replace')
            command = [sys.executable, '-X', 'faulthandler', str(Path(__file__).resolve()), '--worker',
                       '--start-dir', str(start), '--timeout', str(args.timeout), *(['-v'] if args.verbose else []), *group]
            running.append((index, group, log, time.monotonic(),
                            subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                             env={**os.environ, 'PYTHONIOENCODING': 'utf-8', 'HF_HUB_OFFLINE': '1'})))
        print(f'{len(modules)} modules in {len(groups)} workers', flush=True)
        totals = {'ran': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
        reasons: dict[str, int] = {}  # why tests were skipped, and how many
        measured: dict[str, float] = {}
        failed: list[tuple[int, str]] = []
        try:
            for index, group, log, started, process in running:
                code = process.wait()
                taken = time.monotonic() - started
                log.seek(0)
                output, report = [], None
                for line in log:
                    if line.startswith(MARK):
                        report = json.loads(line[len(MARK):])
                    else:
                        output.append(line)
                log.close()
                if report:
                    measured.update(report['durations'])
                    for key in totals:
                        totals[key] += report[key]
                    for reason, count in report.get('reasons', {}).items():
                        reasons[reason] = reasons.get(reason, 0) + count
                title = f"worker {index}: {len(group)} modules, {'passed' if code == 0 else f'FAILED (exit {code})'} in {taken / 60:.1f} min"
                if code != 0:
                    failed.append((index, title))
                    if report is None:
                        output.append(f'\nThe worker ended before its report; its modules were: {" ".join(group)}\n')
                if github and code == 0:
                    print(f'::group::{title}', flush=True)
                    sys.stdout.writelines(output)
                    print('::endgroup::', flush=True)
                else:
                    print(f'===== {title}', flush=True)
                    sys.stdout.writelines(output)
                sys.stdout.flush()
        except BaseException:  # Ctrl+C, or the runner failing: no worker outlives it
            for *_, log, _, process in running:
                process.kill()
                process.wait()
                log.close()
            raise
    wall = time.monotonic() - began
    print(f"\nRan {totals['ran']} tests in {len(groups)} workers in {wall / 60:.1f} min "
          f"({sum(measured.values()) / 60:.1f} min of module time); failures={totals['failures']} "
          f"errors={totals['errors']} skipped={totals['skipped']}")
    for name, seconds in sorted(measured.items(), key=lambda item: -item[1])[:10]:
        print(f'  {seconds:7.1f}s  {name}')
    if reasons:
        print('Skipped, by reason:')
        for reason, count in sorted(reasons.items(), key=lambda item: -item[1]):
            print(f'  {count:5d}  {reason}')
    if args.record and measured:
        DURATIONS.write_text(json.dumps(dict(sorted({**recorded, **measured}.items())), indent=1) + '\n', encoding='utf-8')
    for index, title in failed:
        print(f'::error::{title}' if github else title)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
