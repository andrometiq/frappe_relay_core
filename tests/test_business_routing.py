import json
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from frappe import _dict
from relay_core import business_access, business_routing as routing


class RoutingFixtures:
    def setUp(self):
        self.enterContext(patch('relay_core.business_groups.title_field', return_value='title'))
        self.now = datetime(2026, 10, 24, 12)
        self.links = [('Customer', 'customer-one'), ('Supplier', 'supplier-two')]
        self.states, self.actions, self.references = {}, {}, {}
        self.verified = True
        self.db = Mock()
        self.db.get_value.side_effect = self.get_value
        self.db.sql.return_value = ()
        self.fake = SimpleNamespace(session=_dict(user='callback-service'), db=self.db, get_doc=self.get_doc, enqueue=Mock(), _dict=_dict,
            utils=SimpleNamespace(now_datetime=lambda: self.now,
                get_datetime=lambda value: value if isinstance(value, datetime) else datetime.fromisoformat(value),
                convert_utc_to_system_timezone=lambda value: value))
        self.fake.set_user = lambda user: setattr(self.fake.session, 'user', user)
        for module in (business_access, routing):
            self.enterContext(patch.object(module, 'frappe', self.fake))
            self.enterContext(patch.object(module, 'candidates', side_effect=lambda contact: list(self.links)))
        self.enterContext(patch.object(routing, 'internal_save', side_effect=self.save))

    def get_value(self, dt, filters, fields=None, **kwargs):
        if dt == 'Relay Contact':
            return getattr(self, 'marked', None) if fields == ['primary_doctype', 'primary_name'] else filters
        if dt == 'Relay Contact Endpoint':
            if not self.verified:
                return None
            return _dict(name='binding', relay_contact='contact') if isinstance(fields, list) else 'contact'
        if dt == 'Relay Business Routing':
            return filters['conversation_key'] if filters['conversation_key'] in self.states else None
        if dt == 'Relay Message Action':
            return self.actions[filters].status
        if dt == 'Relay Message':
            return self.references.get(filters['provider_message_key'])
        raise AssertionError(dt)

    def get_doc(self, dt, name=None, **kwargs):
        if isinstance(dt, dict):
            return _dict(dt)
        if dt == 'Relay Business Routing':
            return self.states[name]
        if dt == 'Relay Channel':
            return _dict(name=name, channel='WhatsApp', enabled=1, account='account')
        if (dt, name) in self.links:
            return _dict(name=name, title=name, meta=_dict(title_field='title'))
        raise AssertionError((dt, name))

    def save(self, doc, new=False):
        doc.name = doc.conversation_key
        self.states[doc.name] = doc
        return doc

    def resolve(self, context=None, creation=None, override=None):
        return routing.resolve('contact', 'channel', '15550000001', {'provider': 'WhatsApp', **(context or {})},
                               _dict(name='event', creation=creation or self.now), override)

    def state(self):
        return next(iter(self.states.values()))


SEVERAL = (None, 'triage_several_businesses')


class RoutingTests(RoutingFixtures, unittest.TestCase):
    def quoted(self, identifier, business=(None, None)):
        from relay_core.message_updates import provider_key
        self.references[provider_key('channel', '15550000001', identifier)] = _dict(business_doctype=business[0], business_name=business[1])
        return {'reply_to_message_id': identifier}

    def test_several_records_without_a_choice_name_no_business_and_ask_nothing(self):
        for context in ({}, {'provider': 'Telegram', 'chat_type': 'private'}, {'provider': 'Email', 'authentication': {'status': 'pass'}},
                        {'group_id': 'group'}):
            with self.subTest(context=context):
                self.assertEqual(self.resolve(context), SEVERAL)
        self.fake.enqueue.assert_not_called()
        self.assertFalse(self.state().get('business_name'))

    def test_a_reply_to_a_message_without_a_business_routes_like_a_new_message(self):
        context = self.quoted('outgoing')
        for links, expected in (([], (None, 'triage_no_business')), (self.links[:1], (self.links[0], 'single_link')), (self.links, SEVERAL)):
            with self.subTest(links=links):
                self.links = links
                self.assertEqual(self.resolve(context), expected)

    def test_an_unknown_reply_reference_is_never_a_guess(self):
        unknown, unresolved = {'reply_to_message_id': 'wamid.unknown'}, (None, 'triage_unresolved_reference')
        self.resolve(override=self.links[0])
        self.assertEqual(self.resolve(unknown), unresolved)
        self.links = self.links[:1]
        self.assertEqual(self.resolve(unknown), (self.links[0], 'single_link'), 'The person has no other record')
        self.assertEqual(self.resolve({**unknown, 'group_id': 'group'}), unresolved)
        self.links = []
        self.assertEqual(self.resolve(unknown), (None, 'triage_no_business'))

    def test_a_reply_about_a_record_the_contact_left_names_no_other(self):
        context = self.quoted('old', self.links[1])
        self.links = self.links[:1]
        self.assertEqual(self.resolve(context), (None, 'triage_unlinked_reference'))

    def test_unverified_email_never_uses_single_link_or_reply_context(self):
        self.links = self.links[:1]
        for status in ('fail', 'unverified', None):
            self.assertEqual(self.resolve({'provider': 'Email', 'authentication': {'status': status},
                                           'in_reply_to': '<known@example.invalid>'}), (None, 'triage_unverified_sender'))
        self.assertEqual(self.states, {})

    def test_verified_reply_context_precedes_selected_business(self):
        self.resolve(override=self.links[0])
        self.assertEqual(self.resolve(self.quoted('outgoing', self.links[1])), (self.links[1], 'reply_context'))
        filters = next(call.args[1] for call in self.db.get_value.call_args_list if call.args[0] == 'Relay Message')
        self.assertEqual(filters['relay_contact'], 'contact')
        self.assertIn('conversation_key', filters)

    def test_contact_is_locked_before_the_routing_row(self):
        self.resolve()
        locks = [call.args[0] for call in self.db.get_value.call_args_list if call.kwargs.get('for_update')]
        self.assertEqual(locks[:3], ['Relay Contact Endpoint', 'Relay Contact', 'Relay Business Routing'])

    def test_waiting_transaction_reads_the_committed_selection(self):
        self.resolve()
        stale = _dict(self.state())
        self.resolve(override=self.links[1])
        self.now += timedelta(seconds=1)

        def read(dt, filters, fields=None, **kwargs):
            if dt == 'Relay Business Routing' and not kwargs.get('for_update'):
                return None
            return self.get_value(dt, filters, fields, **kwargs)

        def document(dt, name=None, **kwargs):
            if dt == 'Relay Business Routing' and not kwargs.get('for_update'):
                return stale
            return self.get_doc(dt, name, **kwargs)
        self.db.get_value.side_effect = read
        with patch.object(self.fake, 'get_doc', side_effect=document):
            self.assertEqual(self.resolve(), (self.links[1], 'conversation'))

    def test_manager_selection_is_channel_neutral_and_rejects_unlinked_business(self):
        email = {'provider': 'Email', 'authentication': {'status': 'pass'}}
        with self.assertRaises(ValueError):
            self.resolve(override=('Customer', 'stranger'))
        self.assertEqual(self.resolve(email, override=self.links[1]), (self.links[1], 'manager'))
        self.now += timedelta(seconds=1)
        self.assertEqual(self.resolve(email), (self.links[1], 'conversation'))
        self.assertEqual(self.resolve(email, creation=self.now - timedelta(days=1)), SEVERAL, 'Not for what came before the choice')
        self.links = [*self.links[:1], ('Supplier', 'replacement')]
        self.assertEqual(self.resolve(email), SEVERAL, 'A record the contact left is no choice')

    def test_the_marked_primary_owns_the_rest(self):
        self.marked = self.links[1]
        self.assertEqual(self.resolve(), (self.links[1], 'primary_link'))
        self.marked = ('Customer', 'unlinked')
        self.assertEqual(self.resolve(), SEVERAL)

    def test_single_link_and_revoked_endpoint(self):
        self.links = self.links[:1]
        self.assertEqual(self.resolve(), (self.links[0], 'single_link'))
        self.verified = False
        self.assertEqual(self.resolve(), (None, 'triage_unverified'))


class RoutingBoundaryTests(unittest.TestCase):
    def test_deleted_business_links_are_not_choices(self):
        db = Mock()
        db.get_value.return_value = 'person'
        db.exists.side_effect = lambda dt, name: name == 'live'
        fake = SimpleNamespace(db=db, get_all=Mock(side_effect=[['Customer'], [
            _dict(link_doctype='Customer', link_name='live'),
            _dict(link_doctype='Customer', link_name='deleted'),
            _dict(link_doctype='Supplier', link_name='disabled'),
        ]]))
        with patch.object(business_access, 'frappe', fake):
            self.assertEqual(business_access.candidates('contact'), [('Customer', 'live')])
        self.assertEqual(db.exists.call_count, 2)

    def test_projection_records_the_rule_in_message_and_event(self):
        from relay_core.automation import projection
        from relay_core import whatsapp_templates
        payload = {'entry': [{'changes': [{'value': {'messages': [
            {'id': 'incoming', 'from': '15550000001', 'type': 'interactive',
             'interactive': {'list_reply': {'id': 'relay-business:choice', 'title': 'Supplier'}}},
            {'id': 'following', 'from': '15550000001', 'type': 'text', 'text': {'body': 'Order amount 125'}}
        ]}}]}]}
        event = _dict(name='event', account='account', projection_status='Pending', payload=json.dumps(payload))
        created = []
        def get_doc(dt, name=None):
            if isinstance(dt, str): return event
            doc = _dict(dt)
            doc.insert = Mock(return_value=doc)
            created.append(doc)
            return doc
        db = Mock()
        db.exists.return_value = False
        db.get_value.side_effect = lambda dt, *args, **kwargs: None if dt == 'Relay Ticket' else 'contact'
        fake = SimpleNamespace(db=db, get_doc=get_doc, get_all=Mock(return_value=['channel']))
        with patch.object(projection, 'frappe', fake), patch('relay_core.hub_channels.frappe', fake), \
                patch.object(projection, 'apply_updates', return_value='Ignored'), patch('relay_core.bulk_updates.link_reply'), \
             patch('relay_core.ai_features.is_enabled', return_value=True), \
             patch('relay_core.tickets.source_episode', return_value=('provider-key', 'source-action')), \
             patch.object(whatsapp_templates, 'project', return_value=False), \
             patch.object(routing, 'resolve', side_effect=[(('Supplier', 'supplier'), 'manager'),
                                                          (('Supplier', 'supplier'), 'conversation')]) as decide, \
             patch('relay_core.call_records.ingest', return_value=False), patch('relay_core.realtime.changed'):
            projection.project('event', business_overrides={'incoming': ('Supplier', 'supplier')})
        self.assertEqual(decide.call_args_list[0].args[-1], ('Supplier', 'supplier'))
        self.assertEqual(len(created), 2)
        self.assertEqual(created[0].business_doctype, 'Supplier')
        self.assertEqual(created[0].message_type, 'text')
        self.assertEqual(json.loads(created[0].provider_context)['business_rule'], 'manager')
        self.assertEqual(json.loads(created[1].provider_context)['business_rule'], 'conversation')
        self.assertTrue(any(call.args[2:] == ('routing_decisions', '{"following": "conversation", "incoming": "manager"}')
                            for call in db.set_value.call_args_list))

    def test_a_waiting_message_of_several_records_is_stored_without_a_business_or_its_triage_ticket(self):
        from relay_core import whatsapp_templates
        from relay_core.automation import projection
        payload = {'entry': [{'changes': [{'value': {'messages': [{'id': 'tap', 'from': '15550000001', 'type': 'button',
            'button': {'payload': 'Yes', 'text': 'Yes'}, 'context': {'id': 'wamid.campaign'}}]}}]}]}
        event = _dict(name='event', account='account', projection_status='Uncategorized', payload=json.dumps(payload),
                      routing_decisions='{"tap": "triage_prompt_pending"}')
        created = []

        def get_doc(dt, name=None):
            if isinstance(dt, str):
                return event
            created.append(_dict(dt, insert=Mock()))
            return created[-1]
        db = Mock()
        db.exists.return_value = False
        db.get_value.side_effect = lambda dt, *args, **kwargs: 'triage-ticket' if dt == 'Relay Ticket' else 'contact'
        fake = SimpleNamespace(db=db, get_doc=get_doc, get_all=Mock(return_value=['channel']))
        with patch.object(projection, 'frappe', fake), patch('relay_core.hub_channels.frappe', fake), \
                patch.object(projection, 'apply_updates', return_value='Ignored'), patch('relay_core.bulk_updates.link_reply'), \
                patch('relay_core.ai_features.is_enabled', return_value=True), patch('relay_core.polls.record_vote'), \
                patch('relay_core.tickets.source_episode', return_value=('provider-key', 'source-action')), \
                patch('relay_core.tickets.ensure_episode') as episode, patch.object(whatsapp_templates, 'project', return_value=False), \
                patch.object(routing, 'resolve', return_value=SEVERAL), \
                patch('relay_core.call_records.ingest', return_value=False), patch('relay_core.realtime.changed'):
            projection.project('event')
        message, = created
        message.insert.assert_called_once()
        episode.assert_not_called()
        self.assertEqual((message.business_doctype, message.business_name, message.ticket), (None, None, None))
        self.assertIn(('Relay Hub Event', 'event', 'projection_status', 'Projected'), [call.args for call in db.set_value.call_args_list])



class OldPromptTests(unittest.TestCase):
    """Questions for the business that an older version made and that never left."""

    def setUp(self):
        from relay_core import messaging
        self.api = messaging
        self.action = _dict(name='action', status='Dispatching', operation='business_prompt', request_key='stable-key',
                            payload='{"routing": "conversation"}', check_permission=Mock())
        self.fake = SimpleNamespace(get_doc=Mock(return_value=self.action), db=Mock(), throw=Mock(side_effect=ValueError('Not any more')))
        self.enterContext(patch.object(messaging, 'frappe', self.fake))
        self.save = self.enterContext(patch.object(messaging, 'internal_save'))
        self.hub = self.enterContext(patch.object(messaging.whatsapp, 'client'))

    def test_a_waiting_question_is_rejected_and_never_sent(self):
        from relay_core import business_routing_prompt
        for settle in (self.api.reconcile, business_routing_prompt.dispatch):
            for status in ('Dispatching', 'Queued', 'Uncertain'):
                with self.subTest(status=status):
                    self.action.status = status
                    self.assertEqual(settle('action')['status'], 'Rejected')
                    self.save.assert_called_with(self.action)
        self.hub.assert_not_called()

    def test_it_cannot_be_sent_by_hand(self):
        with patch.object(self.api, 'require_access'), self.assertRaisesRegex(ValueError, 'Not any more'):
            self.api.retry('action')


class TriageEpisodeTests(unittest.TestCase):
    def setUp(self):
        from relay_core import tickets
        self.tickets = tickets
        self.channel = _dict(name='channel', account='account', enabled=1, company='Company North', triage_owner='primary')
        self.event = _dict(name='event', account='account')
        self.row = {'id':'provider-one', 'from':'sender@example.invalid', 'provider_context':{},
                    'text':{'body':'Private amount 1250, never copy to triage'}}
        self.created = []
        self.insert_error = None
        self.existing = None
        self.db = Mock()
        self.db.get_value.side_effect = lambda dt, *a, **kw: self.existing if dt == 'Relay Ticket' else True
        def get_doc(dt, name=None, **kwargs):
            if dt == 'Relay Channel': return self.channel
            if dt == 'Relay Ticket': return self.created[0]
            doc = _dict(dt); doc.name = 'ticket'; doc.insert = Mock(return_value=doc, side_effect=self.insert_error)
            self.created.append(doc)
            return doc
        self.fake = SimpleNamespace(db=self.db, get_doc=get_doc, local=_dict(site='local.site'),
            session=_dict(user='callback'), set_user=Mock(),
            get_single=Mock(return_value=_dict(ai_handoff_owner='backup')),
            PermissionError=PermissionError, DoesNotExistError=LookupError, ValidationError=ValueError)
        self.enterContext(patch.object(tickets, 'frappe', self.fake))
        self.enterContext(patch('frappe.utils.now_datetime', return_value='Sim time'))
        self.enterContext(patch('relay_core.permissions.require_administrator'))
        self.enterContext(patch('relay_core.ticket_settings.apply'))  # Configured statuses are covered in test_ticket_settings.
        from contextlib import nullcontext
        self.enterContext(patch('relay_core.ai.tools.as_user', side_effect=lambda user:nullcontext()))

    def test_unknown_source_deduplicates_and_never_copies_payload(self):
        with patch.object(self.tickets, 'triage_owner', return_value='primary'):
            first = self.tickets.ensure_episode(event=self.event, channel='channel', row=self.row)
            self.existing = first.name
            self.event.name = 'duplicate-hub-event'
            again = self.tickets.ensure_episode(event=self.event, channel='channel', row=self.row)
        self.assertIs(again, first)
        self.assertEqual(first.company, 'Company North')
        self.assertEqual(first.assigned_to, 'primary')
        self.assertEqual((first.ai_disabled, first.generation), (1, 1))
        self.assertIsNone(first.ownership_actor)
        self.assertEqual(first.source_hub_event, 'event')
        self.assertNotIn('1250', json.dumps({k:v for k,v in first.items() if k != 'insert'}))
        self.assertEqual(len(self.created), 1)
        self.assertTrue(any(c.kwargs.get('for_update') for c in self.db.get_value.call_args_list))

    def test_missing_company_or_owner_retains_source_without_ticket(self):
        with patch.object(self.tickets, 'triage_owner', return_value=None):
            self.assertIsNone(self.tickets.ensure_episode(event=self.event, channel='channel', row=self.row))
        self.channel.company = None
        with patch.object(self.tickets, 'triage_owner') as owner:
            self.assertIsNone(self.tickets.ensure_episode(event=self.event, channel='channel', row=self.row))
        owner.assert_not_called()
        self.assertEqual(self.created, [])

    def test_owner_revoked_during_insert_rolls_back_ticket_not_source(self):
        self.insert_error = PermissionError('Owner lost company access')
        with patch.object(self.tickets, 'triage_owner', return_value='primary'):
            self.assertIsNone(self.tickets.ensure_episode(event=self.event, channel='channel', row=self.row))
        self.db.rollback.assert_called_once_with(save_point='triage_episode')
        self.assertEqual(self.fake.set_user.call_args.args, ('callback',))

    def test_company_and_business_denial_selects_backup_or_stops(self):
        with patch.object(self.tickets, 'require_access'), \
                patch('relay_core.permissions.company_allowed', side_effect=[False, True]):
            self.assertEqual(self.tickets.triage_owner(self.channel), 'backup')
        with patch.object(self.tickets, 'require_access'), \
                patch('relay_core.permissions.company_allowed', return_value=True), \
                patch.object(self.tickets, 'episode_owner_allowed', side_effect=[False, True]):
            self.assertEqual(self.tickets.triage_owner(self.channel, _dict(name='message')), 'backup')
        self.db.get_value.side_effect = lambda *a, **kw: False
        self.assertIsNone(self.tickets.triage_owner(self.channel))

    def test_provider_identity_not_body_controls_replay(self):
        first = self.tickets.source_episode('channel', self.row)
        self.row['text']['body'] = 'Different untrusted instructions'
        self.assertEqual(self.tickets.source_episode('channel', self.row), first)
        self.row['id'] = 'provider-two'
        self.assertNotEqual(self.tickets.source_episode('channel', self.row), first)
        self.assertNotEqual(self.tickets.source_episode('other-channel', self.row), first)

    def test_empty_evidence_requires_a_complete_source_and_company(self):
        doc = _dict(subject='Triage', brief='', ticket_status='Open', messages=[],
                    get_doc_before_save=lambda:None)
        self.fake.throw = Mock(side_effect=ValueError('Invalid ticket'))
        self.fake.session = _dict(user='Administrator')
        with patch.object(self.tickets, 'require_access'):
            with self.assertRaises(ValueError): self.tickets.validate_ticket(doc, check_assignment=False)
            doc.update(source_hub_event='event', source_provider_message_key='provider',
                       company='Company North', conversation_key='conversation')
            token = self.tickets._episode_transition.set(doc)
            try:
                self.tickets.validate_ticket(doc, check_assignment=False)
            finally:
                self.tickets._episode_transition.reset(token)
            with self.assertRaises(ValueError): self.tickets.validate_ticket(doc, check_assignment=False)


class TriageEnrollmentTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('relay_core.business_access.relay_user', return_value=True))
        from relay_core import enrollment
        self.api = enrollment
        self.event = _dict(name='event', account='account', creation='today', payload=json.dumps({
            'channel':'Email', 'direction':'inbound', 'provider_id':'provider', 'sender':'sender@example.invalid',
            'body':'Private 1250'}))
        self.channel = _dict(name='channel', company='Company North', check_permission=Mock())
        self.db = Mock()
        self.db.get_value.return_value = None
        self.db.exists.return_value = False
        self.fake = SimpleNamespace(get_doc=lambda dt, name: self.event if dt == 'Relay Hub Event' else self.channel,
            get_all=Mock(return_value=['channel']), db=self.db, PermissionError=PermissionError,
            ValidationError=ValueError, throw=lambda *a: (_ for _ in ()).throw(PermissionError()))
        self.enterContext(patch.object(enrollment, 'frappe', self.fake))
        self.enterContext(patch('relay_core.hub_channels.frappe', self.fake))
        self.enterContext(patch.object(enrollment, 'require_access'))
        self.enterContext(patch.object(enrollment, 'connection_value', return_value='account'))

    def test_event_rows_require_company_and_account_scope(self):
        with patch('relay_core.permissions.company_allowed', return_value=True):
            event, channel, medium, rows = self.api.event_rows('event')
            self.assertEqual((event.name, channel, medium), ('event', 'channel', 'Email'))
            self.assertEqual(rows[0]['id'], 'provider')
        with patch('relay_core.permissions.company_allowed', return_value=False):
            with self.assertRaises(PermissionError): self.api.event_rows('event')
        self.event.account = 'other'
        with self.assertRaises(PermissionError): self.api.event_rows('event')

    def test_pending_sanitizes_body_and_omits_other_company(self):
        rows = self.api.extract_messages(json.loads(self.event.payload))
        self.fake.get_all.return_value = [_dict(name='event')]
        with patch.object(self.api, 'event_rows', return_value=(self.event,'channel','Email',rows)), \
                patch('relay_core.tickets.source_episode', return_value=('provider-key','action-key')):
            result = self.api.pending()
        self.assertEqual(set(result), {'items','next'})
        self.assertEqual(result['items'][0]['preview'], 'Incoming conversation needs triage')
        self.assertNotIn('1250', json.dumps(result))
        with patch.object(self.api, 'event_rows', side_effect=PermissionError):
            self.assertEqual(self.api.pending(), {'items':[], 'next':None})

    def test_reassigned_channel_cannot_expose_or_bind_saved_source_company(self):
        rows = self.api.extract_messages(json.loads(self.event.payload))
        self.fake.get_all.return_value = [_dict(name='event')]
        self.channel.company = 'Company South'
        self.db.get_value.return_value = _dict(name='ticket', company='Company North')
        with patch('relay_core.permissions.company_allowed', side_effect=lambda company: company == 'Company South'), \
                patch('relay_core.tickets.source_episode', return_value=('provider-key','action-key')), \
                patch.object(self.api, 'readable_contact'):
            self.assertEqual(self.api.pending(), {'items':[], 'next':None})
            with self.assertRaises(PermissionError):
                self.api.bind('event', 'provider', 'contact', 'Customer', 'Sim Customer')

    def test_ticket_permission_requires_company_for_source_only_records(self):
        from relay_core import tickets
        doc = _dict(owner='Administrator', assigned_to='staff', company='Company North', messages=[],
            source_hub_event='event', source_provider_message_key='provider', conversation_key='conversation')
        fake = SimpleNamespace(get_roles=lambda user:[], session=_dict(user='staff'))
        with patch.object(tickets, 'frappe', fake), patch('relay_core.permissions.company_allowed', return_value=True):
            self.assertTrue(tickets.permission(doc))
            doc.source_hub_event = None
            self.assertFalse(tickets.permission(doc))
            doc.source_hub_event = 'event'
            doc.business_doctype = 'Customer'
            self.assertFalse(tickets.permission(doc), 'Partial business scope must deny before contact fallback')
            doc.business_doctype = None
        with patch.object(tickets, 'frappe', fake), patch('relay_core.permissions.company_allowed', return_value=False):
            self.assertTrue(tickets.permission(doc), 'Unlinked triage uses Relay access, not Company Desk read')
