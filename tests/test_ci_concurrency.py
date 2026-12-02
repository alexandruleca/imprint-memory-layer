"""CI concurrency: pushes to dev and main finish; pull requests cancel (ADR 0294)."""

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CI = ROOT / '.github' / 'workflows' / 'ci.yml'
BRANCH_TESTS = ROOT / '.github' / 'workflows' / 'branch-tests.yml'


def _cancel_in_progress(path: Path) -> object:
    workflow = yaml.safe_load(path.read_text(encoding='utf-8'))
    return workflow['concurrency']['cancel-in-progress']


def _event_cancels(expression: str, event_name: str) -> bool:
    """Evaluate the workflow's cancel-in-progress expression for one event name."""
    match = re.fullmatch(
        r"\$\{\{\s*github\.event_name\s*==\s*'([^']+)'\s*\}\}",
        expression.strip(),
    )
    if not match:
        raise AssertionError(f'unexpected cancel-in-progress expression: {expression!r}')
    return event_name == match.group(1)


class CiConcurrencyTests(unittest.TestCase):
    def test_ci_cancels_only_pull_request_runs(self):
        expression = _cancel_in_progress(CI)
        self.assertIsInstance(expression, str)
        self.assertFalse(_event_cancels(expression, 'push'))
        self.assertFalse(_event_cancels(expression, 'workflow_dispatch'))
        self.assertTrue(_event_cancels(expression, 'pull_request'))

    def test_branch_tests_still_cancel_superseded_task_branches(self):
        self.assertIs(_cancel_in_progress(BRANCH_TESTS), True)


if __name__ == '__main__':
    unittest.main()
