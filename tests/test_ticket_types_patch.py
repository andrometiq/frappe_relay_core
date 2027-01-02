"""The patch that adds ticket types with descriptions. No site data is touched."""
import types
import unittest
from unittest.mock import patch

from relay_core import ticket_settings
from relay_core.patches.v1_0 import add_ticket_types_with_descriptions as module


class Site:
    """Ticket types by name; like MariaDB, a name matches in any case."""

    def __init__(self, **rows):
        self.rows = {name.replace('_', ' '): dict(row) for name, row in rows.items()}
        self.db = types.SimpleNamespace(count=lambda doctype: len(self.rows), exists=self.exists, get_value=self.get_value,
                                        set_value=lambda doctype, name, field, value: self.rows[name].update({field: value}))

    def exists(self, doctype, label):
        return next((name for name in self.rows if name.lower() == label.lower()), None)

    def get_value(self, doctype, name, field):
        if isinstance(name, dict):
            return next((key for key, row in self.rows.items() if row.get('fallback')), None)
        return self.rows[name].get(field)

    def get_doc(self, values):
        return types.SimpleNamespace(insert=lambda ignore_permissions: self.rows.update({values['label']: dict(values)}))


class TypesPatchTests(unittest.TestCase):
    def run_on(self, site, times=1):
        with patch.object(module, 'frappe', site), patch.object(ticket_settings, 'frappe', site):
            for _ in range(times):
                module.execute()
        return site.rows

    def test_new_types_get_descriptions_and_old_ones_stay_as_they_are(self):
        rows = self.run_on(Site(**{'Order_Request': {'colour': 'red'}, 'Details_Change': {'colour': 'red'}, 'Employee_Query': {'description': 'Own words'}}), times=2)
        self.assertEqual(rows['Order Request'], {'colour': 'red'}, 'An AI no longer chooses a type without a description')
        self.assertNotIn('Details change', rows)
        self.assertEqual(rows['Details Change']['colour'], 'red')
        self.assertTrue(rows['Details Change']['description'])
        self.assertEqual(rows['Employee Query'], {'description': 'Own words'})
        self.assertNotIn('Employee Requirement', rows)
        self.assertEqual(len(rows), len(module.TYPES) + 2)
        self.assertEqual([name for name, row in rows.items() if row.get('fallback')], ['Other'])

    def test_a_chosen_fallback_stays_and_a_site_without_types_gets_none(self):
        self.assertNotIn('fallback', self.run_on(Site(General={'fallback': 1}))['Other'])
        self.assertEqual(self.run_on(Site()), {})

    def test_every_description_fits(self):
        for label, _, description in module.TYPES:
            self.assertLessEqual(len(description), ticket_settings.DESCRIPTION_LENGTH, label)


if __name__ == '__main__':
    unittest.main()
