"""Strict SQL query-count budgets, N+1 guards, and composite index EXPLAIN verification against MariaDB."""
import os
import unittest

SITES_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', 'sites'))
SITE_NAME = 'relay-ai-test.local'


def _site_available():
    return os.path.isdir(os.path.join(SITES_DIR, SITE_NAME))


@unittest.skipUnless(_site_available(), f'{SITE_NAME} site not available')
class LiveSqlQueryBudgetTests(unittest.TestCase):
    """Run real endpoints on relay-ai-test.local and enforce strict upper bounds on SQL query counts."""

    @classmethod
    def setUpClass(cls):
        cls._orig_cwd = os.getcwd()
        os.chdir(SITES_DIR)
        import frappe
        cls.frappe = frappe
        cls._connected_here = False
        if not getattr(getattr(frappe, 'local', None), 'db', None):
            frappe.init(site=SITE_NAME)
            frappe.connect()
            cls._connected_here = True
        frappe.set_user('Administrator')
        cls.orig_sql = frappe.db.sql

        # Discover fixtures on the test site.
        chat = cls.orig_sql(
            "SELECT business_doctype, business_name, last_contact FROM `tabRelay Chat` "
            "WHERE business_doctype != 'Relay Contact' ORDER BY last_message_at DESC LIMIT 1",
            as_dict=True,
        )
        cls.sample_chat = chat[0] if chat else None
        contact = cls.orig_sql(
            "SELECT name FROM `tabRelay Contact` ORDER BY last_message_at DESC LIMIT 1",
            as_dict=True,
        )
        cls.sample_contact = contact[0].name if contact else None
        ticket = cls.orig_sql(
            "SELECT name FROM `tabRelay Ticket` ORDER BY creation DESC LIMIT 1",
            as_dict=True,
        )
        cls.sample_ticket = ticket[0].name if ticket else None
        staff = cls.orig_sql(
            """SELECT DISTINCT u.name FROM `tabUser` u
               JOIN `tabHas Role` r ON r.parent = u.name
               WHERE u.enabled = 1 AND u.name NOT IN ('Administrator', 'Guest')
                 AND r.role IN ('Relay Communication User', 'Relay Communication Manager')
               ORDER BY u.name ASC LIMIT 1""",
            pluck=True,
        )
        cls.staff_user = staff[0] if staff else None

    @classmethod
    def tearDownClass(cls):
        cls.frappe.db.sql = cls.orig_sql
        if cls._connected_here:
            cls.frappe.destroy()
        os.chdir(cls._orig_cwd)

    def _count_sql(self, user, fn):
        frappe = self.frappe
        frappe.set_user(user)
        # Warm metadata caches once so we measure steady-state request SQL budgets.
        fn()
        frappe.cache.delete_keys('relay-*')
        queries = []

        def spy(query, values=None, *args, **kwargs):
            qstr = str(query)
            if not qstr.lstrip().upper().startswith(('EXPLAIN', 'SHOW')):
                queries.append(qstr)
            return self.orig_sql(query, values, *args, **kwargs)

        frappe.db.sql = spy
        try:
            result = fn()
        finally:
            frappe.db.sql = self.orig_sql
        return len(queries), queries, result

    def _assert_budget(self, label, user, max_queries, fn):
        count, queries, result = self._count_sql(user, fn)
        self.assertLessEqual(
            count,
            max_queries,
            f'{label} ({user}) executed {count} SQL queries (budget <= {max_queries}):\n'
            + '\n'.join(f'  {i + 1}. {" ".join(q.split())[:140]}' for i, q in enumerate(queries[:25])),
        )
        return result

    def test_inbox_directory_sql_budgets(self):
        from relay_core import inbox
        for user in filter(None, ('Administrator', self.staff_user)):
            self._assert_budget('inbox.directory(business, all)', user, 16,
                                lambda: inbox.directory(rows='business', mode='all'))
            self._assert_budget('inbox.directory(business, unread)', user, 16,
                                lambda: inbox.directory(rows='business', mode='unread'))
            self._assert_budget('inbox.directory(business, unlinked)', user, 8,
                                lambda: inbox.directory(rows='business', mode='unlinked'))
            self._assert_budget('inbox.directory(business, assigned=me)', user, 10,
                                lambda: inbox.directory(rows='business', assigned='me'))
            self._assert_budget('inbox.directory(business, reply=needed)', user, 16,
                                lambda: inbox.directory(rows='business', reply='needed'))
            self._assert_budget('inbox.directory(business, reply=waiting)', user, 20,
                                lambda: inbox.directory(rows='business', reply='waiting'))
            self._assert_budget('inbox.directory(contact, all)', user, 14,
                                lambda: inbox.directory(rows='contact', mode='all'))
            self._assert_budget('inbox.directory(contact, unread)', user, 14,
                                lambda: inbox.directory(rows='contact', mode='unread'))

    def test_queue_counts_sql_budgets(self):
        from relay_core import queue_counts
        for user in filter(None, ('Administrator', self.staff_user)):
            self._assert_budget('queue_counts.read(business)', user, 10,
                                lambda: queue_counts.read(rows='business'))
            self._assert_budget('queue_counts.read(contact)', user, 8,
                                lambda: queue_counts.read(rows='contact'))

    def test_business_inbox_open_and_messages_sql_budgets(self):
        if not self.sample_chat:
            self.skipTest('No business chat on test site')
        from relay_core import business_inbox, conversation_threads
        dt, dn = self.sample_chat.business_doctype, self.sample_chat.business_name
        for user in filter(None, ('Administrator', self.staff_user)):
            self._assert_budget('business_inbox.open', user, 28,
                                lambda: business_inbox.open(dt, dn))
            self._assert_budget('business_inbox.messages', user, 18,
                                lambda: business_inbox.messages(dt, dn))
            self._assert_budget('conversation_threads.threads', user, 18,
                                lambda: conversation_threads.threads(doctype=dt, name=dn))

    def test_business_groups_sql_budgets(self):
        from relay_core import business_groups
        for user in filter(None, ('Administrator', self.staff_user)):
            self._assert_budget('business_groups.browse(root)', user, 10,
                                lambda: business_groups.browse())
            if self.sample_chat:
                dt = self.sample_chat.business_doctype
                self._assert_budget(f'business_groups.browse({dt})', user, 6,
                                    lambda: business_groups.browse(doctype=dt))

    def test_tickets_and_dashboard_sql_budgets(self):
        from relay_core import ticket_dashboard, tickets
        for user in filter(None, ('Administrator', self.staff_user)):
            self._assert_budget('tickets.directory(all)', user, 12,
                                lambda: tickets.directory())
            self._assert_budget('tickets.directory(with_total=1)', user, 16,
                                lambda: tickets.directory(with_total=1))
            self._assert_budget('tickets.dashboard', user, 20,
                                lambda: tickets.dashboard())
            self._assert_budget('ticket_dashboard.todo', user, 24,
                                lambda: ticket_dashboard.todo())
            if self.sample_ticket:
                tn = self.sample_ticket
                self._assert_budget('tickets.read', user, 22,
                                    lambda: tickets.read(tn))

    def test_collaboration_and_api_messages_sql_budgets(self):
        if not self.sample_contact:
            self.skipTest('No contact on test site')
        from relay_core import api, collaboration
        cn = self.sample_contact
        for user in filter(None, ('Administrator', self.staff_user)):
            self._assert_budget('collaboration.comments', user, 14,
                                lambda: collaboration.comments(cn))
            res = self._assert_budget('api.messages', user, 20,
                                      lambda: api.messages(cn))
            msg_names = [row['name'] for row in res['items'][:20]]
            if msg_names:
                self._assert_budget('api.message_snapshots(20)', user, 16,
                                    lambda: api.message_snapshots(cn, msg_names))

    def test_batch_primaries_has_zero_n_plus_1(self):
        from relay_core import business_access
        contacts = self.orig_sql("SELECT name FROM `tabRelay Contact` LIMIT 20", pluck=True)
        if len(contacts) < 2:
            self.skipTest('Need at least 2 Relay Contacts')
        # Single batch call must stay O(1) queries (<= 6), not 3 * N.
        self._assert_budget('business_access.primaries(20)', 'Administrator', 6,
                            lambda: business_access.primaries(contacts))

    def test_v3_composite_indexes_exist_and_are_used_in_explain(self):
        from relay_core.patches.v1_0 import install_v3_indexes
        self.frappe.set_user('Administrator')
        install_v3_indexes.execute()
        expected_indexes = {
            'tabRelay Chat': {'relay_chat_time', 'relay_chat_contact_time'},
            'tabRelay Message': {'relay_contact_dir_endpoint_time', 'relay_ticket_name'},
            'tabRelay Ticket': {
                'relay_ticket_status_creation',
                'relay_ticket_status_modified',
                'relay_ticket_record_status',
                'relay_ticket_assignee_status_creation',
                'relay_ticket_modified_assignee',
            },
            'tabRelay Ticket Message': {'relay_ticket_msg_parent_idx', 'relay_ticket_msg_lookup'},
            'tabRelay Ticket Status': {'relay_ticket_status_state_order'},
            'tabRelay Conversation Assignment': {'relay_assignment_user_contact', 'relay_assignment_team_contact'},
            'tabRelay Conversation State': {'relay_user_starred', 'relay_contact_presence'},
            'tabRelay Business Conversation State': {'relay_business_presence'},
            'tabRelay Contact': {'relay_contact_activity'},
            'tabRelay Message Action': {'relay_action_source_creation', 'relay_action_outbound'},
            'tabRelay Flow Action': {'relay_flow_action_ticket_run', 'relay_flow_action_ticket_status'},
            'tabRelay Automation Run': {'relay_automation_run_ticket'},
            'tabRelay Message Feedback': {'relay_feedback_msg_name'},
            'tabRelay Business Group Claim': {'relay_group_claim_assignee'},
        }
        for table, wanted in expected_indexes.items():
            actual = {row['Key_name'] for row in self.orig_sql(f'SHOW INDEX FROM `{table}`', as_dict=True)}
            missing = wanted - actual
            self.assertFalse(missing, f'Missing indexes on {table}: {sorted(missing)}')

        # Verify MariaDB EXPLAIN uses key composite indexes (no table scan / filesort).
        today = self.frappe.utils.today()
        exp_resolved = self.orig_sql(
            "EXPLAIN SELECT name, creation FROM `tabRelay Ticket` "
            "WHERE ticket_status = 'Closed' AND modified >= %s",
            (today,),
            as_dict=True,
        )
        self.assertEqual(exp_resolved[0]['key'], 'relay_ticket_status_modified')
        self.assertNotIn('filesort', exp_resolved[0].get('Extra') or '')

        exp_recent = self.orig_sql(
            "EXPLAIN SELECT name, subject, creation FROM `tabRelay Ticket` "
            "WHERE ticket_status = 'Open' ORDER BY creation DESC LIMIT 10",
            as_dict=True,
        )
        self.assertEqual(exp_recent[0]['key'], 'relay_ticket_status_creation')
        self.assertNotIn('filesort', exp_recent[0].get('Extra') or '')

        exp_assign = self.orig_sql(
            "EXPLAIN SELECT relay_contact FROM `tabRelay Conversation Assignment` "
            "WHERE assigned_to = 'Administrator'",
            as_dict=True,
        )
        self.assertEqual(exp_assign[0]['key'], 'relay_assignment_user_contact')


if __name__ == '__main__':
    unittest.main()
