"""Keep prose lines in agent instructions and the Board, Dispatcher and dashboard guides small enough to edit."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = (
    ROOT / "AGENTS.md",
    ROOT / "CLAUDE.md",
    ROOT / "docs/tasks.md",
    ROOT / "docs/dashboard.md",
    *sorted((ROOT / "docs/dispatcher").glob("*.md")),
    *sorted((ROOT / "docs/agents").glob("*.md")),
)
FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")


class DocsLayoutTests(unittest.TestCase):
    def test_prose_line_length_and_hard_breaks(self):
        for page in PAGES:
            fence = ""
            lines = page.read_text(encoding="utf-8").splitlines()
            frontmatter = lines[0] == "---"
            for number, line in enumerate(lines, 1):
                if frontmatter:
                    if number > 1 and line == "---":
                        frontmatter = False
                    continue
                marker = FENCE.match(line)
                if marker:
                    delimiter, rest = marker.groups()
                    if not fence:
                        fence = delimiter
                    elif delimiter.startswith(fence) and not rest.strip():
                        fence = ""
                    continue
                if fence:
                    continue
                with self.subTest(page=str(page.relative_to(ROOT)), line=number):
                    self.assertFalse(line.endswith("  "), "avoid Markdown hard breaks")
                    if not line.lstrip().startswith(("|", "#")):
                        self.assertLessEqual(len(line), 600, "break long prose after a semicolon or comma")
