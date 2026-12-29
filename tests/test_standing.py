"""The same standing instruction must survive installation and resumption."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from peos_standing import HEADING, attach, standing


class StandingInstruction(unittest.TestCase):
    def test_one_instruction_for_both_layouts(self):
        line = standing(ROOT)
        self.assertIn('今回の処理票', line)
        self.assertIn('相づちや雑談', line)
        self.assertIn(line, (ROOT / 'docs/FULL_PORTABLE_JP.md').read_text().splitlines())
        with TemporaryDirectory() as folder:
            owner = Path(folder)
            public = owner / 'public'
            public.mkdir()
            for p in (public / 'AGENTS.md', owner / 'AGENTS.md', public / 'REINJECT_FIRST.txt'):
                p.write_text((ROOT / p.name).read_text())
            initial = attach(owner, 'existing', full=True)
            self.assertEqual(initial, 'existing\n' + line)
            self.assertEqual(attach(public, initial, full=True), initial)
            self.assertEqual(attach(owner, initial, full=True), initial)
            (owner / 'AGENTS.md').write_text(HEADING + '\n\nchanged\n')
            with self.assertRaises(ValueError):
                standing(owner)

    def test_core_does_not_install_full_instruction(self):
        self.assertEqual(attach(ROOT, 'existing', full=False), 'existing')

    def test_missing_duplicate_or_ambiguous_rule_is_rejected(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            entry = (ROOT / 'REINJECT_FIRST.txt').read_text()
            (root / 'AGENTS.md').write_text((ROOT / 'AGENTS.md').read_text())
            for invalid in ('', entry + entry, entry + standing(ROOT) + '\n',
                            HEADING + '\nmissing blank line'):
                (root / 'REINJECT_FIRST.txt').write_text(invalid)
                with self.subTest(sample=len(invalid)), self.assertRaises(ValueError):
                    standing(root)

    def test_reinjection_end_marker_covers_restart_instructions(self):
        text = (ROOT / 'REINJECT_FIRST.txt').read_text()
        self.assertEqual(text.count('END_OF_REINJECT_FIRST'), 1)
        self.assertIn('docs/FULL_LIBRARY_JP.md', text)
        self.assertTrue(text.rstrip().endswith('END_OF_REINJECT_FIRST'))
