"""CI concurrency: a started run on dev or main finishes; other runs cancel (ADR 0294).

The concurrency block's expressions are evaluated here for each kind of run that
starts ci.yml, with the contexts GitHub gives it, so a change to the rule is
checked against every trigger rather than against the expression's text.
"""

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / '.github' / 'workflows'

_TOKEN = re.compile(
    r"\s*(?:(?P<string>'(?:[^']|'')*')|(?P<op>==|!=|&&|\|\||!|\(|\))"
    r"|(?P<literal>true|false|null)\b|(?P<path>[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*)*))")
_TEMPLATE = re.compile(r'\$\{\{(.*?)\}\}')


def _tokens(expression: str) -> list[tuple[str, object]]:
    tokens, at = [], 0
    while at < len(expression.rstrip()):
        match = _TOKEN.match(expression, at)
        if not match or match.end() == at:
            raise ValueError(f'unsupported expression at {expression[at:]!r}; extend this evaluator')
        at = match.end()
        if match['string'] is not None:
            tokens.append(('value', match['string'][1:-1].replace("''", "'")))
        elif match['literal'] is not None:
            tokens.append(('value', {'true': True, 'false': False, 'null': None}[match['literal']]))
        elif match['path'] is not None:
            tokens.append(('path', match['path']))
        else:
            tokens.append(('op', match['op']))
    return tokens


def _truthy(value: object) -> bool:
    return value not in (False, None, '', 0)


def _equal(left: object, right: object) -> bool:
    if isinstance(left, str) and isinstance(right, str):
        return left.casefold() == right.casefold()  # GitHub compares strings ignoring case
    return left == right


def evaluate(expression: str, context: dict) -> object:
    """The value of a GitHub Actions expression built from context paths, string
    literals, ``==``, ``!=``, ``!``, ``&&``, ``||`` and parentheses, with GitHub's
    semantics: ``||`` and ``&&`` return an operand, string comparison ignores case."""
    tokens = _tokens(expression)
    position = 0

    def peek() -> tuple[str, object] | None:
        return tokens[position] if position < len(tokens) else None

    def take(op: str) -> bool:
        nonlocal position
        if peek() == ('op', op):
            position += 1
            return True
        return False

    def primary() -> object:
        nonlocal position
        token = peek()
        if token is None:
            raise ValueError(f'expression ends early: {expression!r}')
        if take('('):
            value = either()
            if not take(')'):
                raise ValueError(f'unclosed parenthesis: {expression!r}')
            return value
        if take('!'):
            return not _truthy(primary())
        position += 1
        kind, value = token
        if kind == 'value':
            return value
        if kind == 'path':
            found: object = context
            for part in str(value).split('.'):
                found = found.get(part) if isinstance(found, dict) else None
            return found
        raise ValueError(f'unexpected {value!r} in {expression!r}')

    def comparison() -> object:
        left = primary()
        while True:
            if take('=='):
                left = _equal(left, primary())
            elif take('!='):
                left = not _equal(left, primary())
            else:
                return left

    def both() -> object:
        left = comparison()
        while take('&&'):
            right = comparison()
            left = right if _truthy(left) else left
        return left

    def either() -> object:
        left = both()
        while take('||'):
            right = both()
            left = left if _truthy(left) else right
        return left

    value = either()
    if position != len(tokens):
        raise ValueError(f'unexpected {tokens[position][1]!r} in {expression!r}')
    return value


def resolve(template: object, context: dict) -> object:
    """A workflow value with its ``${{ }}`` parts evaluated, as GitHub does."""
    if not isinstance(template, str):
        return template
    whole = _TEMPLATE.fullmatch(template.strip())
    if whole:
        return evaluate(whole[1], context)

    def text(match: re.Match) -> str:
        value = evaluate(match[1], context)
        return '' if value is None else str(value).lower() if isinstance(value, bool) else str(value)

    return _TEMPLATE.sub(text, template)


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding='utf-8'))


def _triggers(workflow: dict) -> dict:
    return workflow.get('on', workflow.get(True))  # YAML 1.1 reads a bare `on` as true


def push(branch: str) -> dict:
    return {'github': {'event_name': 'push', 'ref': f'refs/heads/{branch}', 'head_ref': ''}}


def dispatch(branch: str) -> dict:
    return {'github': {'event_name': 'workflow_dispatch', 'ref': f'refs/heads/{branch}', 'head_ref': ''}}


def pull_request(head: str, number: int = 12) -> dict:
    return {'github': {'event_name': 'pull_request', 'ref': f'refs/pull/{number}/merge', 'head_ref': head}}


class EvaluatorTests(unittest.TestCase):
    """The evaluator follows GitHub's rules, so the workflow checks below can be trusted."""

    def test_operators_follow_github_semantics(self):
        context = {'github': {'ref': 'refs/heads/dev', 'head_ref': ''}}
        self.assertEqual(evaluate("github.head_ref || github.ref", context), 'refs/heads/dev')
        self.assertIs(evaluate("github.ref != 'refs/heads/dev' && github.ref != 'refs/heads/main'", context), False)
        self.assertIs(evaluate("github.ref == 'REFS/HEADS/DEV'", context), True)
        self.assertIs(evaluate("!(github.ref == 'refs/heads/main')", context), True)
        self.assertIsNone(evaluate('github.missing.path', context))
        self.assertEqual(resolve('ci-${{ github.head_ref || github.ref }}', context), 'ci-refs/heads/dev')

    def test_an_unsupported_expression_fails_loudly(self):
        with self.assertRaises(ValueError):
            evaluate("contains(github.ref, 'dev')", {})


class CiConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.workflow = _workflow('ci.yml')
        self.concurrency = self.workflow['concurrency']

    def cancels(self, context: dict) -> object:
        return resolve(self.concurrency['cancel-in-progress'], context)

    def group(self, context: dict) -> object:
        return resolve(self.concurrency['group'], context)

    def test_a_started_run_on_a_pushed_base_branch_is_never_cancelled(self):
        pushed = _triggers(self.workflow)['push']['branches']
        self.assertEqual(set(pushed), {'dev', 'main'})
        for branch in pushed:
            with self.subTest(branch=branch):
                self.assertIs(self.cancels(push(branch)), False)
                self.assertIs(self.cancels(dispatch(branch)), False)

    def test_base_branch_runs_share_one_group_per_branch(self):
        # One running and one pending run per branch: a newer push replaces only the pending one.
        self.assertEqual(self.group(push('dev')), self.group(dispatch('dev')))
        self.assertNotEqual(self.group(push('dev')), self.group(push('main')))

    def test_a_pull_request_never_shares_the_base_branch_group(self):
        # A dev→main pull request cancels its own older run, never dev's push run.
        self.assertIs(self.cancels(pull_request('dev')), True)
        self.assertNotEqual(self.group(pull_request('dev')), self.group(push('dev')))
        self.assertNotEqual(self.group(pull_request('main')), self.group(push('main')))

    def test_pull_request_and_task_branch_runs_cancel_their_older_run(self):
        # A pull request's newer push, or a newer manual run on a Task branch, cancels
        # the older run in its own group, which no dev or main run shares.
        task = 'task/ab123-some-work'
        self.assertIs(self.cancels(pull_request(task)), True)
        self.assertEqual(self.group(pull_request(task)), f'ci-{task}')
        self.assertIs(self.cancels(dispatch(task)), True)
        self.assertEqual(self.group(dispatch(task)), f'ci-refs/heads/{task}')
        for base in ('dev', 'main'):
            self.assertNotIn(self.group(push(base)), {self.group(pull_request(task)), self.group(dispatch(task))})


class BranchTestsConcurrencyTests(unittest.TestCase):
    def test_a_task_branch_push_cancels_its_older_branch_test(self):
        workflow = _workflow('branch-tests.yml')
        self.assertEqual(set(_triggers(workflow)['push']['branches-ignore']), {'dev', 'main'})
        concurrency = workflow['concurrency']
        self.assertIs(resolve(concurrency['cancel-in-progress'], push('task/ab123-some-work')), True)
        self.assertEqual(resolve(concurrency['group'], push('task/ab123-some-work')),
                         'branch-tests-refs/heads/task/ab123-some-work')


if __name__ == '__main__':
    unittest.main()
