import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / 'tools'))
from check_repo import audit, relative_links_broken, validate_plan
from build_plan import render


class DocumentIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.items=json.loads((ROOT/'planning/work_items.json').read_text(encoding='utf-8'))['items']

    def test_actual_docs_integrity(self):
        self.assertEqual(audit(), [])

    def test_duplicate_or_missing_work_ids_rejected(self):
        corrupt=[dict(x) for x in self.items]
        corrupt[5]['id']=corrupt[4]['id']
        self.assertTrue(any('W01–W32' in x for x in validate_plan(corrupt)))

    def test_forward_dependency_rejected(self):
        corrupt=[dict(x) for x in self.items]
        corrupt[2]['depends_on']=['W14']
        self.assertTrue(any('future or cyclic' in x for x in validate_plan(corrupt)))

    def test_missing_outcome_rejected(self):
        corrupt=[dict(x) for x in self.items]
        corrupt[0]['outcome']=''
        self.assertTrue(any('missing why/outcome' in x for x in validate_plan(corrupt)))

    def test_missing_relative_link_detected(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            p=Path(d)/'bad.md'
            p.write_text('[fail](missing.md)',encoding='utf-8')
            self.assertEqual(len(relative_links_broken(p)), 1)

    def test_roadmap_deterministic(self):
        self.assertEqual(render(self.items),render(json.loads(json.dumps(self.items))))


if __name__ == '__main__':
    unittest.main()
