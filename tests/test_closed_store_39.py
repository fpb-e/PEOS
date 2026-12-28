"""CM-006. A missing archive is distinct from a wrong target or a damaged database."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import test_sync_claims_36 as fixtures
from peos_turn_closure import archive, recover


class Recovery(unittest.TestCase):
    def setUp(self):
        self.sample = fixtures.CaptureClaims()
        self.sample.setUp()
        self.sample.label('台帳同期済・再取得照合済')
        self.args = self.sample.args
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)

    def test_no_schema_or_changes_until_observed(self):
        with self.assertRaisesRegex(ValueError, '^archive table absent$'):
            recover(self.db, *self.args)
        self.assertEqual(self.db.execute('SELECT name FROM main.sqlite_master').fetchall(), [])
        self.assertEqual(self.db.total_changes, 0)
        archive(self.db, *self.args, self.sample.f.final)
        self.assertEqual(recover(self.db, *self.args)['previous_assistant_final'], self.sample.f.final)

    def test_target_validation_precedes_inspection(self):
        with self.assertRaisesRegex(ValueError, '^destination$'):
            recover(self.db, *self.args[:2], 'elsewhere', 261)

    def test_damaged_table_still_raises_sql_error(self):
        self.db.execute('CREATE TABLE endpoints(k TEXT PRIMARY KEY)')
        with self.assertRaises(sqlite3.OperationalError):
            recover(self.db, *self.args)

    def test_invalid_db_is_not_a_missing_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'broken.sqlite'
            path.write_bytes(b'!bad!'*200)
            db = sqlite3.connect(path)
            try:
                with self.assertRaises(sqlite3.DatabaseError):
                    recover(db, *self.args)
            finally:
                db.close()

    def test_view_is_not_a_table(self):
        self.db.execute('CREATE VIEW endpoints AS SELECT NULL AS k, NULL AS p, NULL AS h')
        with self.assertRaisesRegex(ValueError, '^invalid archive schema$'):
            recover(self.db, *self.args)

    def test_existing_table_without_pair_or_with_bad_digest(self):
        archive(self.db, *self.args, self.sample.f.final)
        for sql in ("UPDATE endpoints SET h='damaged'", 'DELETE FROM endpoints'):
            self.db.execute(sql)
            with self.assertRaisesRegex(ValueError, '^missing or corrupt$'):
                recover(self.db, *self.args)

    def test_missing_file_open_failure_is_not_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'absent.sqlite'
            with self.assertRaises(sqlite3.OperationalError):
                sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)
            self.assertFalse(path.exists())

if __name__ == "__main__":
    unittest.main()
