"""Event match boundaries and exclusive, durable inbound admission."""
import json
import time
import unittest
from unittest.mock import Mock, patch

from frappe import _dict
from relay_core.ai import matching, adapter, service as ai
from relay_core.automation import service, queue
from relay_core.flows import service as flows


def no_contact():
    """A sender without a Contact name, so only emails and phones are masked."""
    return patch.object(matching.frappe, 'db', Mock(**{'get_value.return_value': None}))


class MatchingTests(unittest.TestCase):
    def result(self, first, second, human=False):
        return matching.validate_result({'scores': [{'id':'one','score':first}, {'id':'two','score':second}],
                                         'human_request':human}, {'one','two'})

    def test_confidence_and_margin_boundaries(self):
        for first, second, selected in [(.85,.70,'one'), (.849,.1,None), (.85,.701,None),
                                        (.9,.9,None), (1,.85,'one'), (.95,.8,'one')]:
            self.assertEqual(self.result(first, second)['selected'], selected)
        self.assertIsNone(self.result(1, 0, True)['selected'])

    def test_human_request_requires_explicit_intent(self):
        for text in ('Person in charge listed on invoice', 'agent commission 1250', 'staff payment',
                     'human resources balance', 'I want a human resources balance', 'Who is the agent?', 'person please call',
                     "I don't want to talk to a human", 'No need to speak with staff'):
            with self.subTest(text=text): self.assertFalse(matching.human_request(text))
        for text in ('Talk to a human', 'Please connect me with an agent', 'I want a human',
                     'Transfer me to your staff', 'Speak with a real person', 'Human please',
                     'Please hand this to a person', 'I need an operator', 'person', 'Staff.'):
            with self.subTest(text=text): self.assertTrue(matching.human_request(text))

    def test_an_answer_that_did_not_help_reaches_a_person(self):
        for text in ('That was not helpful.', "This doesn't help", 'It did not help me', 'You did not answer my question',
                     'Your reply is unhelpful', 'idhu help aagala', 'You did not understand me'):
            with self.subTest(text=text): self.assertTrue(matching.human_request(text))
        for text in ('Thanks, that helped', 'Which shirt is useful for summer?', "Don't help me with the ledger now",
                     'Can you help me with my order?'):
            with self.subTest(text=text): self.assertFalse(matching.human_request(text))

    def test_malformed_and_untrusted_output(self):
        valid = {'scores':[{'id':'one','score':.95}], 'human_request':False}
        for value in (None, [], {}, dict(valid, extra=True), dict(valid, human_request=1),
                      dict(valid, scores=[]), dict(valid, scores=[{'id':'other','score':1}]),
                      dict(valid, scores=[{'id':'one','score':True}]),
                      dict(valid, scores=[{'id':'one','score':float('nan')}]),
                      dict(valid, scores=[{'id':'one','score':float('inf')}]),
                      dict(valid, scores=[{'id':'one','score':1.01}]),
                      dict(valid, scores=[{'id':'one','score':.95,'sql':'select'}])):
            with self.subTest(value=value), self.assertRaises(ValueError):
                matching.validate_result(value, {'one'})
        with self.assertRaises(ValueError):
            matching.validate_result({'scores':[{'id':'one','score':1}]*2, 'human_request':False}, {'one','two'})

    def test_no_candidate_exact_trigger_duplicate_and_human_precedence(self):
        doc = _dict(content='/ledger')
        skills = [_dict(name='one', exact_trigger='/ledger')]
        with patch.object(adapter, 'match') as model:
            self.assertIsNone(matching.select(doc, [], 'run', time.monotonic()+10)['selected'])
            self.assertEqual(matching.select(doc, skills, 'run', time.monotonic()+10)['selected'], 'one')
            skills.append(_dict(name='two', exact_trigger='/ledger'))
            self.assertIsNone(matching.select(doc, skills, 'run', time.monotonic()+10)['selected'])
            doc.content = 'Talk to a human'
            skills[0].exact_trigger = doc.content
            self.assertEqual(matching.select(doc, skills, 'run', time.monotonic()+10)['method'], 'human')
        model.assert_not_called()

    def test_button_trigger_uses_payload_not_display_label(self):
        doc = _dict(content='Ledger', provider_context={'provider':'WhatsApp','original_message_type':'button'},
                    message_data={'selection_type':'template_button','selection_id':'ledger_button'})
        self.assertEqual(matching.trigger(doc), 'ledger_button')

    def test_single_candidate_still_requires_match_and_only_targets_are_disclosed(self):
        skill = _dict(name='one', target='Explain supplier ledger', instructions='private owner memory',
                      ai_model='model', daily_limit=1, allowed_tools='private contracts')
        with patch.object(adapter,'match',return_value={'scores':[{'id':'one','score':.2}], 'human_request':False}) as model, \
                patch.object(service,'reserve_attempt') as reserve, no_contact():
            self.assertIsNone(matching.select(_dict(content='Weather', channel='channel'), [skill], 'run', 123)['selected'])
        owner = _dict(name='matching:channel', daily_limit=1, daily_spend_cap_usd=2)
        model.assert_called_once_with('model',[{'id':'one','target':'Explain supplier ledger'}],'Weather','run',123,
                                      skill=owner)
        reserve.assert_called_once_with(owner)

    def test_matching_budget_is_shared_and_independent_of_candidate_order(self):
        skills = [_dict(name='A', daily_limit=1, ai_model='model', target='A'),
                  _dict(name='B', daily_limit=100, ai_model='model', target='B')]
        counters = {}
        cache = Mock()
        cache.make_key.side_effect = lambda key: key
        def incr(key):
            counters[key] = counters.get(key, 0) + 1
            return counters[key]
        cache.incr.side_effect = incr
        with patch.object(service, 'now_datetime', return_value=__import__('datetime').datetime(2026, 10, 25)), \
                patch.object(service.frappe, 'cache', return_value=cache), no_contact(), patch.object(adapter, 'match',
                return_value={'human_request': False, 'scores': [{'id': 'A', 'score': .1}, {'id': 'B', 'score': .98}]}):
            service.reserve_attempt(skills[0])
            for candidates in (skills, list(reversed(skills))):
                result = matching.select(_dict(channel='channel', content='B request'), candidates, 'run', 123)
                self.assertEqual(result['selected'], 'B')
            self.assertEqual(next(v for k, v in counters.items() if ':A:' in k), 1)
            self.assertEqual(next(v for k, v in counters.items() if ':matching:channel:' in k), 2)

    def test_candidate_query_is_bounded_and_scoped(self):
        fake = Mock(); fake.get_all.return_value = ['one','two']
        with patch.object(matching,'frappe',fake), patch('relay_core.business_access.reference',return_value=('Supplier','A')):
            matching.candidates(_dict(channel='channel'))
            self.assertEqual(fake.get_all.call_args.kwargs['filters'], {'channel':'channel','enabled':1})
            self.assertEqual(fake.get_all.call_args.kwargs['or_filters'],
                {'business_doctype':'Supplier','sample_key':'relay-default-skill'})
            fake.get_all.return_value = list(range(21))
            with self.assertRaises(ValueError): matching.candidates(_dict(channel='channel'))

    def test_a_sender_without_a_business_gets_every_channel_skill_only_when_asked(self):
        fake = Mock(); fake.get_all.return_value = ['one']
        with patch.object(matching,'frappe',fake), patch('relay_core.business_access.reference',return_value=None):
            self.assertEqual(matching.candidates(_dict(channel='channel')), [])
            fake.get_all.assert_not_called()
            self.assertEqual(len(matching.candidates(_dict(channel='channel'), without_business=True)), 1)
            self.assertEqual(fake.get_all.call_args.kwargs['filters'], {'channel':'channel','enabled':1})
            self.assertIsNone(fake.get_all.call_args.kwargs['or_filters'])


class AdmissionTests(unittest.TestCase):
    def test_latest_message_does_not_require_ingress_user_read_permission(self):
        fake = Mock(session=_dict(user='integration@example.invalid'))
        fake.get_list.side_effect = PermissionError('Ingress cannot read messages')
        message = _dict(name='MSG-1', relay_contact='contact', channel='channel',
            conversation_key='conversation', sender_endpoint='sender', business_doctype='Supplier', business_name='SUP-1')
        with patch.object(service, 'frappe', fake):
            fake.get_all.return_value = [_dict(name='MSG-1')]
            self.assertTrue(service.latest_message(message))
            fake.get_all.assert_called_once_with('Relay Message', filters={
                'relay_contact': 'contact', 'channel': 'channel', 'direction': 'Incoming',
                'conversation_key': 'conversation', 'business_doctype': 'Supplier', 'business_name': 'SUP-1'},
                fields=['name'], order_by='name desc', limit_page_length=1)
            fake.get_all.return_value = [_dict(name='MSG-2')]
            self.assertFalse(service.latest_message(message))
            fake.get_all.return_value = []
            self.assertFalse(service.latest_message(message))
        fake.get_list.assert_not_called()

    def test_latest_message_keeps_legacy_sender_scope(self):
        fake = Mock()
        fake.get_all.return_value = [_dict(name='MSG-1')]
        message = _dict(name='MSG-1', relay_contact='contact', channel='channel', sender_endpoint='sender')
        with patch.object(service, 'frappe', fake):
            self.assertTrue(service.latest_message(message))
        self.assertEqual(fake.get_all.call_args.kwargs['filters'], {
            'relay_contact': 'contact', 'channel': 'channel', 'direction': 'Incoming', 'sender_endpoint': 'sender'})

    def setUp(self):
        self.fake = Mock(conf={'relay_automation_enabled':1}, session=_dict(user='Administrator'),
                         PermissionError=PermissionError, ValidationError=ValueError)
        self.fake.db.get_value.return_value = None
        self.run = _dict(name='run', status='Pending')
        self.channel = _dict(name='channel', enabled=1, automation_enabled=1, automation_steps=[])
        def doc(values, name=None):
            if values == 'Relay Channel':
                return self.channel
            self.run.update(values)
            return self.run
        self.fake.get_doc.side_effect = doc
        self.message = _dict(name='message', relay_contact='person', channel='channel',
                             direction='Incoming', content='Ledger 1250', message_type='text')
        self.enterContext(patch.object(service,'frappe',self.fake))
        self.notice = self.enterContext(patch('relay_core.ai.handoff.queue_acknowledgement'))
        self.save = self.enterContext(patch.object(service,'internal_save'))
        self.enterContext(patch.object(service,'message_hash',return_value='hash'))
        self.contact = _dict(name='person', automation_generation=0, automation_paused=0, save=Mock())
        self.enterContext(patch.object(service,'lock_contact',return_value=self.contact))
        self.episode = self.enterContext(patch.object(service,'episode',return_value=_dict(name='ticket',ai_disabled=0)))
        self.claims = self.enterContext(patch.object(flows,'claims',return_value=False))
        self.event = self.enterContext(patch.object(flows,'create_event'))
        self.waiting = self.enterContext(patch('relay_core.automation.channel.owns_reply', return_value=False))
        self.confirm = self.enterContext(patch.object(ai,'continue_search',return_value=False))
        self.keyword = self.enterContext(patch('relay_core.opt_out.is_keyword', return_value=False))
        self.settings = self.enterContext(patch('relay_core.features.frappe'))
        self.old = self.enterContext(patch('relay_core.service_window.is_old', return_value=False))
        self.settings.db.get_single_value.return_value = ''
        self.fake.db.exists.return_value = None
        self.staff_reply = self.enterContext(patch('relay_core.ai.hand_over.has_staff_reply', return_value=False))
        self.enterContext(patch('relay_core.tickets._episode_scope', return_value=({}, 'scope')))

    def test_waiting_flow_owns_reply_even_with_search_confirmation_and_reordered_steps(self):
        self.channel.automation_steps = [_dict(step='AI skill', enabled=1, ai_skill='skill', on_reply='Stop')]
        self.claims.return_value = True
        self.waiting.return_value = True
        self.confirm.return_value = True
        with patch('relay_core.automation.channel.identity'):
            self.assertEqual(service.create_run(self.message)['status'], 'Completed')
        self.event.assert_called_once_with(self.message)
        self.confirm.assert_not_called()

    def test_configured_pipeline_is_queued_without_claiming_a_competing_flow(self):
        self.channel.automation_steps = [_dict(step='Assign', enabled=1, team='Support', on_reply='Continue')]
        self.claims.return_value = True
        with patch('relay_core.automation.channel.identity') as identity:
            service.create_run(self.message)
        identity.assert_called_once()
        self.assertEqual(self.run.stage, 'Channel')
        self.event.assert_not_called()
        self.assertEqual(json.loads(self.run.pipeline_state)['steps'][0]['step'], 'Assign')

    def test_disabled_channel_never_starts_flow_or_ai(self):
        self.channel.automation_enabled = 0
        self.claims.return_value = True
        self.assertEqual(service.create_run(self.message), {'status':'Disabled'})
        self.event.assert_not_called(); self.fake.enqueue.assert_not_called()

    def test_an_opt_out_keyword_gets_no_automatic_reply(self):
        self.keyword.return_value = True
        self.claims.return_value = True
        self.assertEqual(service.create_run(self.message), {'status': 'Ignored'})
        self.save.assert_not_called()
        self.event.assert_not_called()
        self.fake.enqueue.assert_not_called()

    def test_flow_and_event_exclusion_with_one_source_journal(self):
        self.claims.return_value = True
        self.assertEqual(service.create_run(self.message), {'name':'run','status':'Completed'})
        self.assertEqual(self.run.stage,'Flow')
        self.event.assert_called_once_with(self.message)
        self.episode.assert_called_once()
        self.fake.enqueue.assert_not_called()
        self.fake.db.get_value.return_value = _dict(name='run',status='Completed')
        service.create_run(self.message)
        self.event.assert_called_once()

    def test_approved_search_precedes_a_competing_flow(self):
        self.claims.return_value=True
        def confirm(run, message):
            run.stage='Event'; run.skill='Event'
            return True
        self.confirm.side_effect=confirm
        self.assertEqual(service.create_run(self.message)['status'],'Pending')
        self.assertEqual(self.run.stage,'Event')
        self.event.assert_not_called()
        self.fake.enqueue.assert_called_once()
        self.confirm.side_effect=ValueError('Changed search scope')
        self.assertEqual(service.create_run(self.message)['status'],'Handoff')
        self.event.assert_not_called()

    def test_unmatched_source_is_admitted_off_projection_queue(self):
        with patch.object(adapter,'match') as model:
            self.assertEqual(service.create_run(self.message)['status'],'Pending')
        self.assertEqual(self.run.stage,'Matching')
        self.event.assert_not_called(); model.assert_not_called()
        self.assertEqual(self.fake.enqueue.call_args.kwargs['queue'],'default')
        self.assertTrue(self.fake.enqueue.call_args.kwargs['enqueue_after_commit'])

    def test_human_request_overrides_explicit_flow_and_suppresses_model(self):
        self.message.content='I want a human'
        self.claims.return_value=True
        self.assertEqual(service.create_run(self.message)['status'],'Handoff')
        self.event.assert_not_called(); self.fake.enqueue.assert_not_called()
        self.episode.assert_called_with(self.run, self.message, hold=True)
        self.assertEqual(self.contact.automation_paused, 0)
        self.assertEqual(self.contact.automation_generation, 0)
        self.contact.save.assert_not_called()
        self.episode.return_value.ai_disabled = 1
        self.assertEqual(service.create_run(self.message)['status'], 'Cancelled')
        self.contact.save.assert_not_called()
        self.event.assert_not_called(); self.fake.enqueue.assert_not_called()

    def test_a_staff_reply_opens_no_episode_but_an_active_one_still_gains_the_message(self):
        self.claims.return_value = True
        self.staff_reply.return_value = True
        self.assertEqual(service.create_run(self.message)['status'], 'Cancelled')
        self.episode.assert_not_called()
        self.staff_reply.assert_called_with('person')
        self.fake.db.exists.assert_called_with('Relay Ticket', {'active_scope_key': 'scope'})
        self.fake.db.exists.return_value = 'TKT-00001'
        self.assertEqual(service.create_run(self.message)['status'], 'Cancelled')
        self.episode.assert_called_once()
        self.event.assert_not_called(); self.fake.enqueue.assert_not_called()

    def test_takeover_and_owner_failure_never_start_handlers(self):
        self.episode.return_value.ai_disabled=1
        self.assertEqual(service.create_run(self.message)['status'],'Cancelled')
        self.episode.side_effect=ValueError('owner unavailable')
        with patch.object(service, 'shared_chat_ticket', return_value=None):
            self.assertEqual(service.create_run(self.message)['status'],'Pending')
        self.assertEqual(self.run.stage,'Triage')
        self.event.assert_not_called(); self.fake.enqueue.assert_not_called()

    def test_a_chat_of_several_records_gets_a_staff_ticket_and_no_ai(self):
        self.episode.side_effect = ValueError('Conversation scope is missing')
        with patch.object(service, 'shared_chat_ticket', return_value='TKT-1') as ticket:
            self.assertEqual(service.create_run(self.message)['status'], 'Handoff')
        ticket.assert_called_once_with(self.run, self.message)
        self.assertEqual((self.run.stage, self.run.ticket), ('Triage', 'TKT-1'))
        self.event.assert_not_called(); self.fake.enqueue.assert_not_called()

    def test_a_chat_staff_hold_gets_no_ticket_without_a_known_business(self):
        with patch('relay_core.tickets._episode_scope', side_effect=ValueError('Conversation scope is missing')):
            for paused, replied in ((1, False), (0, True)):
                with self.subTest(paused=paused, replied=replied):
                    self.contact.automation_paused, self.staff_reply.return_value = paused, replied
                    self.assertEqual(service.create_run(self.message)['status'], 'Cancelled')
        self.episode.assert_not_called(); self.event.assert_not_called(); self.fake.enqueue.assert_not_called()

    def test_an_old_or_automatic_message_starts_nothing(self):
        self.old.return_value = True
        self.assertEqual(service.create_run(self.message), {'status': 'Ignored'})
        self.old.return_value = False
        with patch('relay_core.automatic_texts.is_automatic', return_value=True):
            self.assertEqual(service.create_run(self.message), {'status': 'Ignored'})
        self.save.assert_not_called(); self.episode.assert_not_called(); self.fake.enqueue.assert_not_called()

    def test_test_contacts_limit_automation_to_listed_contacts(self):
        self.settings.db.get_single_value.return_value = 'other\n'
        self.claims.return_value = True
        self.assertEqual(service.create_run(self.message), {'status': 'Disabled'})
        self.save.assert_not_called(); self.episode.assert_not_called(); self.notice.assert_not_called()
        self.event.assert_not_called(); self.fake.enqueue.assert_not_called()
        self.settings.db.get_single_value.return_value = 'other\nperson'
        self.assertEqual(service.create_run(self.message)['status'], 'Completed')
        self.episode.assert_called_once()
        self.event.assert_called_once_with(self.message)

    def test_unlisted_human_request_gets_no_ticket_or_notice(self):
        self.settings.db.get_single_value.return_value = 'other'
        self.message.content = 'I want a human'
        self.assertEqual(service.create_run(self.message), {'status': 'Disabled'})
        self.episode.assert_not_called(); self.notice.assert_not_called()

    def test_both_hooks_and_manual_flow_enqueue_share_admission(self):
        with patch.object(service,'create_run',return_value={'name':'run'}) as admit, \
             patch('relay_core.ai.hand_over.handles',return_value=False):
            flows.on_message(self.message)
            service.on_message(self.message)
        self.assertEqual(admit.call_count,2)
        self.assertNotIn('relay_core.flows.service.on_message',queue.HANDLERS)


def setUpModule():
    """These tests cover AI behavior, so the AI features switch is on."""
    from unittest import addModuleCleanup, mock
    switch = mock.patch('relay_core.ai_features.is_enabled', return_value=True)
    switch.start()
    addModuleCleanup(switch.stop)


if __name__ == '__main__':
    unittest.main()
