"""One ticket for one problem: its sentence, facts and tags, the split and which messages belong to it. No site data is touched."""
import types
import unittest
from unittest.mock import Mock, patch

from relay_core import ticket_problems, ticket_settings

CONTACT, CHANNEL = 'RELAY-CON-0000000001', 'RELAY-CH-0000000001'


def msg(number):
    return f'RELAY-MSG-{number:010d}'


class Doc(dict):
    def __getattr__(self, key):
        return self.get(key)

    def __setattr__(self, key, value):
        self[key] = value

    def set(self, key, rows):
        self[key] = [Doc(row) for row in rows]

    def append(self, key, row):
        self[key].append(Doc(row))


class Site:
    PermissionError = PermissionError

    class DuplicateEntryError(Exception):
        pass

    class UniqueValidationError(Exception):
        pass

    def __init__(self):
        self.tags = {'Urgent': 1, 'Old': 0}
        self.roles = ['Relay Communication User']
        self.docs, self.allowed = {}, True
        self.db = types.SimpleNamespace(get_value=self.get_value, savepoint=Mock(), rollback=Mock(), sql=Mock(return_value=[]))
        self.get_all = Mock(return_value=[])
        self.clear_messages = Mock()

    def throw(self, message, exception=ValueError):
        raise exception(message)

    def get_roles(self, user=None):
        return self.roles

    def has_permission(self, doctype, ptype='read', **kwargs):
        return self.allowed

    def get_value(self, doctype, key, field, **kwargs):
        if doctype == 'Relay Ticket Tag':
            name = key['label'] if isinstance(key, dict) else key
            found = next((tag for tag in self.tags if tag.lower() == name.lower()), None)
            return found if field == 'name' else self.tags.get(found)
        doc = self.docs[key]
        return Doc({name: doc.get(name) for name in field})

    def get_doc(self, doctype, name=None, **kwargs):
        if isinstance(doctype, dict):
            def insert():
                self.tags[doctype['label']] = 1
                return Doc(name=doctype['label'])
            return types.SimpleNamespace(insert=insert)
        return self.docs[name]

    def message(self, number, *, contact=CONTACT, channel=CHANNEL, creation=None, allowed=True):
        check = Mock() if allowed else Mock(side_effect=PermissionError)
        self.docs[msg(number)] = Doc(name=msg(number), relay_contact=contact, channel=channel, creation=creation or f'2027-01-02 10:00:{number:02}',
                                     check_permission=check)
        return msg(number)

    def ticket(self, *messages, name='TKT-00001', **values):
        doc = Doc({'name': name, 'subject': 'Two problems', 'messages': [Doc(message=message) for message in messages],
                   'save': Mock(), 'check_permission': Mock(), **values})
        self.docs[name] = doc
        return doc


class Base(unittest.TestCase):
    def setUp(self):
        self.site = Site()
        for target in (ticket_problems, ticket_settings):
            self.enterContext(patch.object(target, 'frappe', self.site))
        self.enterContext(patch('relay_core.mcp_tools.scope.is_scoped_agent', side_effect=lambda: 'Relay Scoped Agent' in self.site.roles))
        self.enterContext(patch.object(ticket_problems, 'require_access'))
        self.enterContext(patch('relay_core.permissions.readable_contact'))
        self.enterContext(patch('relay_core.api.frappe', self.site))
        self.reference = self.enterContext(patch('relay_core.business_access.reference', return_value=None))


class FieldTests(Base):
    def test_facts_are_up_to_three_short_lines_and_a_note_keeps_its_mark(self):
        lines = ticket_problems.fact_lines('["6 of 8  cartons\\n arrived", {"text": "Bala asks the godown", "note": true}, ""]')
        self.assertEqual(lines, ['6 of 8 cartons arrived', 'note: Bala asks the godown'])
        self.assertEqual(ticket_problems.read_facts('\n'.join(lines)), [{'text': '6 of 8 cartons arrived', 'note': False},
                                                                        {'text': 'Bala asks the godown', 'note': True}])
        for bad in (['a', 'b', 'c', 'd'], ['x' * 161], '{', {'text': 'x'}, 5):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ticket_problems.fact_lines(bad)

    def test_an_old_ticket_without_the_fields_stays_valid_and_reads_empty(self):
        doc = Doc(subject='Old')
        ticket_problems.validate(doc)
        self.assertEqual((doc.need, doc.facts, ticket_problems.read_facts(None)), ('', '', []))

    def test_every_way_to_save_keeps_the_limits(self):
        for bad in (dict(need='x' * 201), dict(facts='a\nb\nc\nd'), dict(tags=[Doc(tag='A'), Doc(tag='A')]),
                    dict(tags=[Doc(tag=str(n)) for n in range(11)])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ticket_problems.validate(Doc(bad))

    def test_need_and_facts_change_together_or_alone(self):
        doc = self.site.ticket(msg(1), facts='Old fact')
        self.assertEqual(ticket_problems.update_need('TKT-00001', ' Send the   price list ')['need'], 'Send the price list')
        self.assertEqual(doc.facts, 'Old fact')
        self.assertEqual(ticket_problems.update_need('TKT-00001', 'Send it', '[]')['facts'], [])
        doc.check_permission.assert_called_with('write')


class TagTests(Base):
    def test_staff_make_a_new_tag_by_using_it_and_case_makes_no_second_one(self):
        self.assertEqual(ticket_problems.find_tags('["urgent", " Urgent ", "New  shop"]'), ['Urgent', 'New shop'])
        self.assertIn('New shop', self.site.tags)

    def test_an_ai_that_answers_customers_uses_only_existing_tags(self):
        self.site.roles = ['Relay Communication User', 'Relay Scoped Agent']
        self.assertEqual(ticket_problems.find_tags(['Urgent', 'Invented']), ['Urgent'])
        self.assertNotIn('Invented', self.site.tags)

    def test_who_may_not_add_tags_is_told(self):
        self.site.allowed = False
        with self.assertRaises(PermissionError):
            ticket_problems.find_tags(['Invented'])

    def test_two_people_who_add_the_same_tag_at_once_share_it(self):
        self.site.get_doc = Mock(return_value=types.SimpleNamespace(insert=Mock(side_effect=self.site.DuplicateEntryError)))
        self.site.db.get_value = Mock(side_effect=[None, 'New shop'])
        self.assertEqual(ticket_problems.find_tags(['New shop']), ['New shop'])
        self.site.db.rollback.assert_called_once_with(save_point='ticket_tag')

    def test_a_tag_that_is_off_stays_but_is_not_given_again(self):
        doc = Doc(tags=[Doc(tag='Old')])
        ticket_problems.set_tags(doc, ['Old', 'Urgent'])
        self.assertEqual([row.tag for row in doc.tags], ['Old', 'Urgent'])
        with self.assertRaisesRegex(ValueError, 'switched off'):
            ticket_problems.set_tags(Doc(tags=[]), ['Old'])

    def test_rows_get_their_tags_and_the_filter_needs_every_tag(self):
        self.site.get_all.side_effect = lambda doctype, **kw: (
            [Doc(parent='TKT-00001', tag='Urgent')] if doctype == 'Relay Ticket Tag Link' else [Doc(name='Urgent', label='Urgent', colour='red')])
        rows = [Doc(name='TKT-00001'), Doc(name='TKT-00002')]
        ticket_problems.add_tags(rows)
        self.assertEqual([row.tags for row in rows], [[{'name': 'Urgent', 'label': 'Urgent', 'colour': 'red'}], []])
        self.site.get_all.side_effect = lambda doctype, **kw: ['Urgent']
        ticket_problems.with_tags('["Urgent"]')
        self.assertEqual(self.site.db.sql.call_args.args[1], {'tags': ('Urgent',), 'count': 1})
        self.assertEqual(ticket_problems.with_tags(['Urgent', 'Unknown']), [])
        for bad in ('[]', '[1]', 'Urgent', ['x'] * 21):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ticket_problems.with_tags(bad)


class SplitTests(Base):
    def setUp(self):
        super().setUp()
        self.insert = self.enterContext(patch('relay_core.tickets.insert_ticket', return_value={'name': 'TKT-00002', 'ticket_status': 'Open'}))
        self.comment = self.enterContext(patch('relay_core.ticket_tags.insert_comment'))
        self.names = [self.site.message(number) for number in (1, 2, 3)]

    def split(self, *messages, **values):
        return ticket_problems.split('TKT-00001', list(messages), 'LR is missing', **values)

    def test_chosen_messages_move_and_both_tickets_name_each_other(self):
        doc = self.site.ticket(*self.names, business_doctype='Customer', business_name='C1')
        self.reference.return_value = ('Customer', 'C1')
        made = self.split(self.names[2], self.names[1])
        self.assertEqual((made['name'], made['subject']), ('TKT-00002', 'LR is missing'))
        values = self.insert.call_args.args[0]
        self.assertEqual([row['message'] for row in values['messages']], self.names[1:], 'Oldest first: the first message starts the ticket')
        self.assertEqual((values['came_from'], values['business_name']), ('TKT-00001', 'C1'))
        self.assertEqual([row.message for row in doc.messages], self.names[:1])
        self.assertEqual([call.args[:2] for call in self.comment.call_args_list], [
            ('TKT-00001', '2 messages moved to TKT-00002: LR is missing'), ('TKT-00002', 'Split from TKT-00001: Two problems')])

    def test_one_message_with_two_problems_stays_in_both(self):
        doc = self.site.ticket(self.names[0])
        self.split(self.names[0])
        self.assertEqual([row.message for row in doc.messages], self.names[:1])
        doc.save.assert_not_called()

    def test_a_message_of_the_chat_that_no_ticket_links_can_move(self):
        doc = self.site.ticket(self.names[0])
        self.split(self.names[1])
        self.assertEqual([row.message for row in doc.messages], self.names[:1])

    def test_a_second_tap_returns_the_first_ticket(self):
        self.site.ticket(self.names[0])
        self.site.get_all.side_effect = lambda doctype, **kw: ([Doc(name='TKT-00002', subject='LR is missing', ticket_status='Open')]
                                                               if doctype == 'Relay Ticket' else self.names[1:2])
        self.assertEqual(self.split(self.names[1])['name'], 'TKT-00002')
        self.insert.assert_not_called()
        self.comment.assert_not_called()

    def test_messages_of_another_chat_record_or_reader_are_refused(self):
        self.site.ticket(self.names[0])
        other, hidden = self.site.message(4, contact='RELAY-CON-0000000002'), self.site.message(5, allowed=False)
        for messages, error in (([other], ValueError), ([hidden], PermissionError), ([], ValueError), ([self.names[0]] * 2, ValueError), (['x'], ValueError)):
            with self.subTest(messages=messages), self.assertRaises(error):
                self.split(*messages)
        self.site.docs['TKT-00001'].update(business_doctype='Customer', business_name='C1')
        self.reference.return_value = ('Customer', 'C2')
        with self.assertRaises(ValueError):
            self.split(self.names[0])
        self.site.docs['TKT-00001'].check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.split(self.names[0])
        self.insert.assert_not_called()

    def test_an_unmatched_message_is_added_once(self):
        doc = self.site.ticket(self.names[0])
        for _ in range(2):
            ticket_problems.add_messages('TKT-00001', self.names[:2])
        self.assertEqual([row.message for row in doc.messages], self.names[:2])


if __name__ == '__main__':
    unittest.main()
