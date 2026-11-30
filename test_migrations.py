import os
import sqlite3
import tempfile
import unittest

from claims import Ledger
from migrations import SchemaError, migrate


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._tmp.name, "ledger.db")

    def tearDown(self):
        self._tmp.cleanup()

    def _version(self, path=None):
        conn = sqlite3.connect(path or self.path)
        try:
            return conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()

    def test_fresh_file_reaches_latest_version(self):
        Ledger(self.path)
        self.assertEqual(self._version(), 2)
        conn = sqlite3.connect(self.path)
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
        self.assertIn("outbox", names)

    def test_reopening_is_a_no_op(self):
        Ledger(self.path)
        Ledger(self.path)
        self.assertEqual(self._version(), 2)

    def test_future_version_is_refused(self):
        conn = sqlite3.connect(self.path)
        conn.execute("PRAGMA user_version = 9")
        conn.close()
        with self.assertRaises(SchemaError):
            Ledger(self.path)

    def test_legacy_file_without_sequencing_is_refused(self):
        conn = sqlite3.connect(self.path)
        conn.execute("CREATE TABLE delivery (id INTEGER PRIMARY KEY, claim INTEGER)")
        conn.commit()
        conn.close()
        with self.assertRaisesRegex(SchemaError, "Recreate"):
            Ledger(self.path)

    def test_failed_step_keeps_previous_version(self):
        conn = sqlite3.connect(":memory:", isolation_level=None)
        steps = [(1, "CREATE TABLE a (x)"), (2, "CREATE TABLE a (x)")]
        with self.assertRaises(sqlite3.OperationalError):
            migrate(conn, steps)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)

    def test_steps_must_start_at_one_and_ascend(self):
        conn = sqlite3.connect(":memory:", isolation_level=None)
        with self.assertRaises(ValueError):
            migrate(conn, [(2, "CREATE TABLE b (x)")])
        with self.assertRaises(ValueError):
            migrate(conn, [(1, "CREATE TABLE b (x)"), (1, "CREATE TABLE c (x)")])


if __name__ == "__main__":
    unittest.main()
