"""One ticket for one problem: its sentence, facts and tags, the split and which messages belong to it. No site data is touched."""
import json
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
        self.get_all = Mock(side_effect=self.incoming)
        self.clear_messages = Mock()

    def incoming(self, doctype, filters=None, **kwargs):
        """The customer's messages among the asked ones; nothing else is stored."""
        return [name for name in filters['name'][1] if self.docs.get(name, {}).get('direction') == 'Incoming'] if doctype == 'Relay Message' else []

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

    def message(self, number, *, contact=CONTACT, channel=CHANNEL, creation=None, allowed=True, direction='Incoming'):
        check = Mock() if allowed else Mock(side_effect=PermissionError)
        self.docs[msg(number)] = Doc(name=msg(number), relay_contact=contact, channel=channel, direction=direction, creation=creation or f'2027-01-02 10:00:{number:02}',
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
        self.enterContext(patch('relay_core.messaging.request_hash', side_effect=lambda key: key))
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


    def test_an_ai_that_cannot_see_a_note_fact_does_not_remove_it(self):
        doc = self.site.ticket(facts='Bill 12\nnote: Ravi calls him')
        self.site.roles = ['Relay Scoped Agent']
        ticket_problems.update_need('TKT-00001', 'Send the LR', ['Bill 13', 'Urgent', 'Third'])
        self.assertEqual(doc.facts, 'Bill 13\nUrgent\nnote: Ravi calls him')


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

    def test_the_customers_message_stays_when_only_our_answers_would_be_left(self):
        answer = self.site.message(4, direction='Outgoing')
        doc = self.site.ticket(self.names[0], answer)
        self.split(self.names[0])
        self.assertEqual([row.message for row in doc.messages], [self.names[0], answer])
        self.assertEqual(self.comment.call_args_list[0].args[1], '1 message also in TKT-00002: LR is missing')
        self.split(answer, request_key='tap-00002')
        self.assertEqual([row.message for row in doc.messages], [self.names[0]], 'An answer alone moves')

    def made_by_keys(self, *made):
        """Splits that are stored, as (name, subject, key)."""
        def rows(doctype, filters=None, **kwargs):
            if doctype == 'Relay Ticket':
                return [Doc(name=name, subject=subject, ticket_status='Open') for name, subject, key in made
                        if filters.get('request_key', key) == key and filters.get('subject', subject) == subject]
            return self.site.incoming(doctype, filters) if doctype == 'Relay Message' else self.names[:1]
        self.site.get_all.side_effect = rows

    def test_a_third_problem_of_the_same_message_gets_its_own_ticket(self):
        self.site.ticket(self.names[0])
        self.made_by_keys(('TKT-00002', 'LR is missing', 'tap-00001'))
        self.assertEqual(self.split(self.names[0], request_key='tap-00001')['name'], 'TKT-00002')
        self.insert.assert_not_called()
        self.split(self.names[0], request_key='tap-00002')
        self.assertEqual(self.insert.call_args.args[0]['request_key'], 'tap-00002')
        # An older screen sends no key: the title tells two problems apart.
        self.assertEqual(self.split(self.names[0])['name'], 'TKT-00002')
        self.insert.reset_mock()
        ticket_problems.split('TKT-00001', self.names[:1], 'Third problem')
        self.insert.assert_called_once()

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


class KeepTests(Base):
    """An AI decides per problem: a new ticket, or the one that is about the same problem."""
    TYPES = ['Order', 'Scheme', 'Other']

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(ticket_settings, 'type_names', return_value=self.TYPES))
        self.enterContext(patch.object(ticket_settings, 'fallback_type', return_value='Other'))
        self.enterContext(patch.object(ticket_settings, 'is_closed', side_effect=lambda doc: doc.ticket_status == 'Closed'))
        self.enterContext(patch.object(ticket_problems, 'open_statuses', return_value=['Open']))
        self.insert = self.enterContext(patch('relay_core.tickets.insert_once', side_effect=self.insert_once))
        self.comment = self.enterContext(patch.object(ticket_problems, 'comment'))
        self.can_have = self.enterContext(patch.object(ticket_problems, 'can_have', return_value=True))
        self.again = self.enterContext(patch('relay_core.ticket_chat.may_open_again', return_value=True))
        self.open_again = self.enterContext(patch('relay_core.ticket_chat.open_again', side_effect=lambda doc, message: doc.update(ticket_status='Open')))
        self.enterContext(patch('relay_core.ticket_tags.message_business', return_value=(None, None)))
        self.names, self.made, self.followers = [self.site.message(number) for number in (1, 2, 3)], {}, []
        self.site.get_all.side_effect = self.stored
        self.site.db.get_value = self.value

    def insert_once(self, values, request_key):
        if request_key not in self.made:
            self.made[request_key] = {'name': f'TKT-{len(self.made) + 10:05}', 'ticket_status': 'Open'}
        return dict(self.made[request_key])

    def value(self, doctype, key, field, **kwargs):
        if doctype == 'Relay Ticket':
            return Doc(self.made[key['request_key']]) if key['request_key'] in self.made else None
        found = self.site.get_value(doctype, key, [field] if isinstance(field, str) else field)
        return found[field] if isinstance(field, str) else found

    def stored(self, doctype, filters=None, **kwargs):
        if doctype != 'Relay Ticket':
            return self.site.incoming(doctype, filters)
        self.assertEqual(filters, {'came_from': 'TKT-00001', 'same_problem': 1}, 'A split ticket is about another problem')
        return self.followers

    def keep(self, *messages, **values):
        return ticket_problems.keep(list(messages), **{'subject': 'Order not received', 'need': 'Check the order of 20 boxes',
                                                       'ticket_type': 'Order', 'request_key': 'run-000001', **values})

    def test_two_problems_of_one_message_make_two_tickets_and_a_retry_none(self):
        first = self.keep(self.names[0])
        second = self.keep(self.names[0], subject='Scheme list', ticket_type='Scheme', request_key='run-000001-2')
        self.assertNotEqual(first['name'], second['name'])
        self.assertEqual(self.keep(self.names[0])['name'], first['name'])
        self.assertEqual(len(self.made), 2)
        self.assertEqual(first['result'], 'created')

    def test_a_ticket_never_has_no_type_no_subject_or_too_much_text(self):
        self.keep(self.names[0], subject='', need='n' * 300, facts=['f' * 500, '', 'two', 'three', 'four'], ticket_type='Invented', tags=['urgent', 'Unknown'])
        values = self.insert.call_args.args[0]
        self.assertEqual((values['ticket_type'], len(values['subject']), len(values['need'])), ('Other', 140, 200))
        self.assertEqual(len(values['facts'].split('\n')), 3)

    def test_a_follow_up_goes_into_its_ticket_once_and_brings_it_up_to_date(self):
        doc = self.site.ticket(self.names[0], ticket_status='Open', ticket_type='Scheme', need='Old', tags=[], facts='Old fact\nnote: Ravi calls him\nnote: Stock is there')
        for _ in range(2):
            result = self.keep(self.names[1], ticket='TKT-00001', need='Tell when 20 boxes come', facts=['20 boxes', 'Asked twice', 'Since Monday'])
        self.assertEqual((result['result'], [row.message for row in doc.messages]), ('added', self.names[:2]))
        self.assertEqual((doc.need, doc.ticket_type), ('Tell when 20 boxes come', 'Scheme'), 'The type stays')
        self.assertEqual(doc.facts.split('\n'), ['20 boxes', 'Asked twice', 'note: Stock is there'])
        self.comment.assert_called_once()
        self.insert.assert_not_called()

    def test_the_type_of_last_resort_gives_way_to_a_better_one(self):
        doc = self.site.ticket(self.names[0], ticket_status='Open', ticket_type='Other', tags=[])
        self.keep(self.names[1], ticket='TKT-00001')
        self.assertEqual(doc.ticket_type, 'Order')

    def test_the_same_ask_after_closing_opens_the_ticket_again(self):
        self.site.ticket(self.names[0], ticket_status='Closed', ticket_type='Order', tags=[])
        self.assertEqual(self.keep(self.names[1], ticket='TKT-00001')['result'], 'reopened')
        self.assertEqual(self.keep(self.names[1], ticket='TKT-00001')['result'], 'added')
        self.open_again.assert_called_once()
        self.insert.assert_not_called()

    def test_after_the_reopen_days_one_new_ticket_follows_the_closed_one(self):
        self.again.return_value = False
        self.site.ticket(self.names[0], ticket_status='Closed', ticket_type='Order', tags=[])
        made = self.keep(self.names[1], ticket='TKT-00001')
        self.assertEqual((made['result'], made['came_from'], self.insert.call_args.args[0]['came_from']), ('followed', 'TKT-00001', 'TKT-00001'))
        self.assertEqual([call.args[0] for call in self.comment.call_args_list], ['TKT-00001', made['name']])
        self.assertEqual(self.insert.call_args.args[0]['same_problem'], 1)
        self.followers = [made['name']]
        self.site.ticket(self.names[1], name=made['name'], ticket_status='Open', ticket_type='Order', tags=[])
        self.assertEqual(self.keep(self.names[2], ticket='TKT-00001', request_key='run-000002')['name'], made['name'])
        self.assertEqual(len(self.made), 1)

    def test_a_repeated_call_never_opens_what_staff_closed_since(self):
        doc = self.site.ticket(self.names[0], ticket_status='Closed', ticket_type='Order', tags=[])
        self.keep(self.names[1], ticket='TKT-00001')
        doc.ticket_status = 'Closed'
        self.assertEqual(self.keep(self.names[1], ticket='TKT-00001')['ticket_status'], 'Closed')
        self.open_again.assert_called_once()
        self.again.return_value = False
        made = self.keep(self.names[2], ticket='TKT-00001', request_key='run-000002')
        self.followers = [made['name']]
        self.site.ticket(self.names[2], name=made['name'], ticket_status='Closed', ticket_type='Order', tags=[])
        self.comment.reset_mock()
        self.assertEqual(self.keep(self.names[2], ticket='TKT-00001', request_key='run-000002')['name'], made['name'])
        self.comment.assert_not_called()

    def test_an_owner_who_cannot_have_it_leaves_the_ticket_without_one_and_staff_are_told(self):
        self.keep(self.names[0], assigned_to='asha@example.com')
        self.assertEqual(self.insert.call_args.args[0]['assigned_to'], 'asha@example.com')
        self.can_have.return_value = False
        for _ in range(2):
            self.keep(self.names[0], assigned_to='gone@example.com', request_key='run-000002')
        self.assertIsNone(self.insert.call_args.args[0]['assigned_to'])
        self.comment.assert_called_once()
        self.assertIn('gone@example.com', self.comment.call_args.args[1])

    def test_the_ai_says_whose_turn_it_is(self):
        self.keep(self.names[0])
        self.assertEqual(self.insert.call_args.args[0]['waiting_for'], 'us')
        doc = self.site.ticket(self.names[0], ticket_status='Open', ticket_type='Order', tags=[])
        self.keep(self.names[1], ticket='TKT-00001', waiting_for='customer')
        self.assertEqual(doc.waiting_for, 'customer')
        self.keep(self.names[2], ticket='TKT-00001')
        self.assertEqual(doc.waiting_for, 'us')
        self.assertEqual(ticket_problems.set_waiting('TKT-00001', 'customer'), {'name': 'TKT-00001', 'waiting_for': 'customer'})
        for call in (lambda: ticket_problems.set_waiting('TKT-00001', 'nobody'), lambda: self.keep(self.names[0], waiting_for='')):
            with self.assertRaises(ValueError):
                call()

    def test_the_title_follows_a_new_need_when_the_ai_wrote_it(self):
        doc = self.site.ticket(self.names[0], ticket_status='Open', ticket_type='Order', tags=[], owner='ai@example.com', need='Cancel it')
        self.keep(self.names[1], ticket='TKT-00001', subject='Keep the order', need='Send it as ordered')
        self.assertEqual(doc.subject, 'Two problems', 'A person made the ticket')
        self.site.roles = ['Relay AI Agent']
        self.keep(self.names[1], ticket='TKT-00001', subject='Other words', need='Send it as ordered')
        self.assertEqual(doc.subject, 'Two problems', 'The need is the same')
        self.keep(self.names[1], ticket='TKT-00001', subject='Order changed', need='Send 5 boxes more')
        self.assertEqual(doc.subject, 'Order changed')

    def test_the_ai_that_answers_gets_no_summary(self):
        row = Doc(name='TKT-00001', subject='LR copy', ticket_type='Order', ticket_status='Open', need='', facts='Bill 12\nnote: Cheque bounced')
        self.site.get_all.side_effect = lambda doctype, fields=(), **kw: self.assertNotIn('brief', fields) or [row]
        self.site.utils = Mock()
        with patch('relay_core.ticket_chat.chat_tickets', return_value=[row]):
            self.assertEqual(ticket_problems.for_ai(Doc()), [{'ticket': 'TKT-00001', 'subject': 'LR copy', 'type': 'Order', 'closed': False, 'need': '', 'facts': ['Bill 12']}])

    def test_a_ticket_of_another_customer_or_without_write_access_is_refused(self):
        self.site.ticket(self.site.message(9, contact='RELAY-CON-0000000002'), ticket_status='Open')
        with self.assertRaises(ValueError):
            self.keep(self.names[0], ticket='TKT-00001')
        self.site.docs['TKT-00001'].check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.keep(self.names[0], ticket='TKT-00001')
        self.insert.assert_not_called()

    def test_a_message_of_another_channel_is_noted_but_not_linked(self):
        doc = self.site.ticket(self.names[0], ticket_status='Open', ticket_type='Order', tags=[])
        other = self.site.message(4, channel='RELAY-CH-0000000002')
        self.keep(other, ticket='TKT-00001', brief='Asked on the second number')
        self.assertEqual(len(doc.messages), 1)
        self.comment.assert_called_once_with('TKT-00001', 'Asked on the second number')

    def run_of(self, *problems):
        rows = [{'ticket': None, 'subject': f'Problem {index}', 'need': '', 'facts': [], 'ticket_type': 'Order', 'tags': [], **row} for index, row in enumerate(problems)]
        return Doc(name='RUN-1', ticket='TKT-00001', decision=json.dumps({'handoff': True, 'problems': rows}))

    def test_a_hand_over_files_every_problem_once(self):
        message = self.site.docs[self.names[1]]
        self.site.ticket(self.names[0], name='TKT-00005', ticket_status='Open', ticket_type='Scheme', tags=[])
        with patch('relay_core.tickets.contact_tickets', return_value=['TKT-00001', 'TKT-00005']):
            run = self.run_of({}, {'ticket': 'TKT-00005', 'need': 'Send the scheme'}, {}, {'ticket': 'TKT-99999'})
            self.assertEqual(ticket_problems.own_problem(run, None)['subject'], 'Problem 0')
            self.assertFalse(ticket_problems.only_follow_ups(run, message))
            for _ in range(2):
                ticket_problems.keep_others(run, message, 'owner@example.com')
            self.assertEqual(sorted(self.made), ['RUN-1-2', 'RUN-1-3'], 'An unknown number is a new problem')
            self.assertEqual({call.args[0]['came_from'] for call in self.insert.call_args_list}, {'TKT-00001'})
            self.assertEqual(self.site.docs['TKT-00005'].need, 'Send the scheme')
            self.made.clear()
            follow = self.run_of({'ticket': 'TKT-00005'})
            self.assertTrue(ticket_problems.only_follow_ups(follow, message))
            ticket_problems.keep_others(follow, message, None)
            self.assertEqual(self.made, {})
        self.assertFalse(ticket_problems.only_follow_ups(Doc(decision=json.dumps({'handoff': True})), message), 'An older decision')


if __name__ == '__main__':
    unittest.main()
