"""NREL's GitHub organization moved to NatLabRockies. Links to the old organization only work while GitHub redirects them."""
import re
import unittest
from pathlib import Path

import omf

ROOT = Path(omf.__file__).parents[1]


class NrelLinkTests(unittest.TestCase):
    def test_sources_and_docs_link_to_the_current_organization(self):
        files = [ROOT / 'readme.md', *Path(omf.omfDir).rglob('*.py'), *Path(omf.omfDir).rglob('*.md')]
        old = re.compile(r'github\.com/nrel/', re.IGNORECASE)
        stale = [f'{path.relative_to(ROOT)}:{number}'
                 for path in files if path.is_file()
                 for number, line in enumerate(path.read_text(errors='replace').splitlines(), 1) if old.search(line)]
        self.assertEqual(stale, [])


if __name__ == '__main__':
    unittest.main()
