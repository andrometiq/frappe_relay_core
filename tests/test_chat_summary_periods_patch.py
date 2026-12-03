"""Chat summary period patch: the old per-address key goes, per-address Relay Memory rows are deleted, the old week
sections of Relay Contact Summary are emptied, and a second run is safe. No site data is touched."""
import contextlib
import importlib
import io
import sys
import types
import unittest
from unittest.mock import Mock, patch

from frappe import _dict

PATCH = 'relay_core.patches.v1_0.use_chat_summary_periods'


class ChatSummaryPeriodsPatchTests(unittest.TestCase):
    def run_patch(self, old_rows, has_index=True, columns=True, db_type='mariadb'):
        db = types.SimpleNamespace(sql_ddl=Mock(), sql=Mock(), delete=Mock(), has_index=Mock(return_value=has_index),
                                   count=Mock(return_value=old_rows), has_column=Mock(return_value=columns))
        fake = types.SimpleNamespace(db=db, conf=_dict(db_type=db_type))
        output = io.StringIO()
        with patch.dict(sys.modules, frappe=fake), contextlib.redirect_stdout(output):
            sys.modules.pop(PATCH, None)
            importlib.import_module(PATCH).execute()
        sys.modules.pop(PATCH, None)
        return db, output.getvalue()

    def test_the_old_key_and_per_address_rows_go_and_the_week_sections_are_emptied(self):
        db, output = self.run_patch(3)
        db.sql_ddl.assert_called_once_with('ALTER TABLE `tabRelay Memory` DROP INDEX relay_memory_key')
        db.delete.assert_called_once_with('Relay Memory', {'relay_contact': ['is', 'not set']})
        self.assertIn('Deleted 3 per-address Relay Memory rows', output)
        [query] = db.sql.call_args.args
        self.assertEqual(query, 'UPDATE `tabRelay Contact Summary` SET `this_week` = NULL, `last_week` = NULL, '
                                '`earlier` = NULL, `week_start` = NULL')
        self.assertNotIn('facts', query)

    def test_a_second_run_or_a_fresh_site_changes_nothing(self):
        db, output = self.run_patch(0, has_index=False, columns=False)
        db.sql_ddl.assert_not_called()
        db.delete.assert_not_called()
        db.sql.assert_not_called()
        self.assertEqual(output, '')

    def test_postgres_drops_the_constraint(self):
        db, _ = self.run_patch(0, db_type='postgres')
        db.sql_ddl.assert_called_once_with('ALTER TABLE "tabRelay Memory" DROP CONSTRAINT IF EXISTS relay_memory_key')
        self.assertIn('"tabRelay Contact Summary"', db.sql.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
