#!/usr/bin/env python3
"""Merge a branch by hand the way Land merges it (ADR 0305).

Run it in a checkout of the base, on the branch that receives the work:

    python scripts/land-adrs.py <branch>   merge <branch>: its new ADRs numbered after the base's,
                                           docs/adr/README.md merged record by record
    python scripts/land-adrs.py --index    after resolving the rest of a merge by hand: rebuild the
                                           Decision log from the records and check the index

A merge whose only conflicts were the ADR index is committed and the branch
fast-forwarded to it. Any other conflict is left in the working tree, with
the branch's records already numbered, for you to resolve and commit.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from imprint import adr_landing  # noqa: E402


def git(*args: str, check: bool = True) -> str:
    proc = subprocess.run(['git', *args], capture_output=True, encoding='utf-8')
    if check and proc.returncode:
        sys.exit(f'git {args[0]}: {(proc.stderr or proc.stdout).strip()}')
    return proc.stdout.strip()


def merge(ref: str) -> int:
    top = git('rev-parse', '--show-toplevel')
    if git('status', '--porcelain', '--untracked-files=no'):
        sys.exit('Commit or set aside your changes first: the merge needs a clean working tree.')
    target, work = git('rev-parse', 'HEAD'), git('rev-parse', '--verify', f'{ref}^{{commit}}')
    message = f'Merge {ref}'
    landed = adr_landing.land(top, target, work, message)
    if landed is None:
        print('No ADR changes to land: merging as usual.')
        return subprocess.run(['git', 'merge', '--no-ff', '--no-edit', '-m', message, ref]).returncode
    for old, new in landed.renumbered.items():
        print(f'docs/adr/{old} lands as docs/adr/{new}')
    if landed.commit:
        git('merge', '--ff-only', landed.commit)
        print(f'Merged {ref} as {landed.commit[:12]}.')
        return 0
    subprocess.run(['git', 'merge', '--no-ff', '--no-commit', '-m', message, landed.source], capture_output=True)
    if landed.index is not None:
        Path(top, adr_landing.INDEX).write_text(landed.index, encoding='utf-8', newline='\n')
        git('add', '--', adr_landing.INDEX)
    left = [name for name in landed.conflicts if name != adr_landing.INDEX or landed.index is None]
    print('Resolve ' + ', '.join(left) + ', run `python scripts/land-adrs.py --index`, then commit.')
    return 1


def index() -> int:
    top = Path(git('rev-parse', '--show-toplevel'))
    folder = top / adr_landing.FOLDER
    text = (folder / 'README.md').read_text(encoding='utf-8')
    if any(line.startswith(('<<<<<<<', '>>>>>>>')) for line in text.splitlines()):
        sys.exit(f'{adr_landing.INDEX} still has conflict markers: resolve its entries first.')
    records = {path.name: path.read_text(encoding='utf-8') for path in sorted(folder.iterdir())
               if adr_landing.RECORD.match(path.name)}
    rebuilt = adr_landing.rebuild_log(text, records)
    if rebuilt != text:
        (folder / 'README.md').write_text(rebuilt, encoding='utf-8', newline='\n')
        print(f'Rebuilt the Decision log in {adr_landing.INDEX}.')
    problems = adr_landing.mismatches(rebuilt, records)
    for problem in problems:
        print(problem)
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    if argv == ['--index']:
        return index()
    if len(argv) == 1 and not argv[0].startswith('-'):
        return merge(argv[0])
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
