"""Keep the current entry points clean and observed messages verbatim."""
from pathlib import Path
import sys, sqlite3, unittest
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'tools'))
import test_sync_claims_36 as sample
from peos_turn_closure import archive, recover, ready

class CurrentDocs(unittest.TestCase):
    def test_documentation_scope(self):
        readmes = [p for d in (root,root/'runtime',root/'downloads') for p in d.glob('*README*.md')]
        self.assertTrue((root/'README.md') in readmes)
        self.assertTrue((root/'runtime/PEOS_RESPONSE_RESTORE_README.md') in readmes)
        for doc in readmes:
            with self.subTest(name=doc.name):
                self.assertNotRegex(doc.read_text(encoding='utf-8'),r'正本指示|上位(?:原本|参照|指定|正本)|fallback_(?:authority|project)')
        text=(root/'README.md').read_text(encoding='utf-8')
        for token in ('rev0.331','rev0.330','旧CURRENT','rev0.280','インストールマニュアル'):
            self.assertIn(token,text)

    def test_confirmed_scope_prefix_drift_not_lost(self):
        f=sample.CaptureClaims()
        f.setUp()
        self.addCleanup(f.doCleanups)
        planned=f.label('検証側の台帳265 同期・再取得照合済み')
        actual=planned.replace('検証側の','')
        with self.assertRaisesRegex(ValueError,'missing or repeated header'):
            ready(*f.args,actual)
        f.f.set_body(actual)
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        result=archive(db,*f.args,f.f.final)
        self.assertFalse(result['header_matches'])
        self.assertEqual(result['sync_label'],'MATCH')
        pair=recover(db,*f.args)
        self.assertEqual(pair['previous_assistant_final']['assistant_verbatim'],actual)
        self.assertEqual(pair['previous_preprocessing_receipt']['header'],planned.splitlines()[0])

# Run with unittest discovery from the package root.
