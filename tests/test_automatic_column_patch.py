"""Relay Message gets its new columns without a copy of the whole table."""
import unittest
from unittest.mock import MagicMock, patch

from relay_core.patches.v1_0 import add_automatic_to_messages as module


class AutomaticColumnPatchTests(unittest.TestCase):
    def run_patch(self, *, has_column=(), db_type='mariadb', indexes=(('relay_contact_time', '`relay_contact`,`relay_timeline_time`'),)):
        fake = MagicMock()
        fake.conf.db_type = db_type
        fake.db.has_column.side_effect = lambda doctype, column: column in has_column
        fake.db.sql.return_value = indexes
        with patch.object(module, 'frappe', fake):
            module.execute()
        return [call.args[0] for call in fake.db.sql_ddl.call_args_list]

    def test_the_time_indexes_go_before_the_column_and_come_back_after_it(self):
        self.assertEqual(self.run_patch(), [
            'ALTER TABLE `tabRelay Message` DROP INDEX `relay_contact_time`',
            'ALTER TABLE `tabRelay Message` ADD COLUMN `automatic` tinyint(4) NOT NULL DEFAULT 0, ADD COLUMN `by_ai` tinyint(4) NOT NULL DEFAULT 0',
            'ALTER TABLE `tabRelay Message` ADD INDEX `relay_contact_time` (`relay_contact`,`relay_timeline_time`)'])

    def test_a_table_without_time_indexes_only_gets_the_column(self):
        self.assertEqual(len(self.run_patch(indexes=())), 1)

    def test_a_site_that_has_the_first_column_gets_only_the_second(self):
        self.assertIn('ALTER TABLE `tabRelay Message` ADD COLUMN `by_ai` tinyint(4) NOT NULL DEFAULT 0', self.run_patch(has_column=('automatic',)))

    def test_nothing_happens_twice_or_on_postgres(self):
        self.assertEqual(self.run_patch(has_column=module.COLUMNS), [])
        self.assertEqual(self.run_patch(db_type='postgres'), [])


if __name__ == '__main__':
    unittest.main()
