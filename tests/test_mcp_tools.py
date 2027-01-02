import importlib
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe

import relay_core.mcp_tools  # noqa: F401  Registers every tool.
from relay_core.mcp_tools import coordination, registry
from relay_core.mcp_tools.registry import READ, SEND, WRITE, check

CON, MSG, KEY, CH = 'RELAY-CON-0000000001', 'RELAY-MSG-0000000002', 'agent-key-0001', 'acme-319480'
TICKET_NAMES = [('relay_core.ticket_settings', 'types_for_ai', []), ('relay_core.ticket_settings', 'tag_names', ['Urgent']), ('relay_core.ticket_settings', 'type_names', ['General']), ('relay_core.ticket_settings', 'status_names', [{'name': 'Open', 'state': 'Open'}])]
EVENT = {'title': 'Spring fair', 'enabled': 1, 'event_starts_on': '2026-12-01', 'audience': ['Customer']}
SKILL = {'title': 'Orders', 'business_doctype': 'Customer', 'instructions': 'Answer order questions.'}
HUB_ONLY = ('enrollment', 'delivery', 'telegram_delivery', 'legacy', 'operations', 'save_connection', 'save_feature',
            'recovery', 'deliveries')

# tool: (arguments, [(module, function, return value)], expected call of the first target as (args, kwargs) or None)
CASES = {
    'guide_read': ({}, [], None),
    'channels_list': ({}, [('relay_core.api', 'channel_options', {'items': []})], ((), {})),
    'settings_read': ({}, [('relay_core.settings', 'connection', {}), ('relay_core.api', 'capabilities', {})], ((), {})),
    'account_overview': ({}, [('relay_core.overview', 'read', {}), ('relay_core.queue_counts', 'read', {})], ((), {})),
    'records_types': ({}, [('relay_core.api', 'business_types', ['Customer'])], ((), {})),
    'records_list': ({'doctype': 'Customer', 'query': 'ac', 'limit': 120}, [('relay_core.business_inbox', 'records', {'items': []})],
                     (('Customer', 'ac', None), {'limit': 120, 'with_total': 1})),
    'records_messages': ({'doctype': 'Customer', 'name': 'C1', 'limit': 5}, [('relay_core.business_inbox', 'messages', {'items': []})],
                         (('Customer', 'C1'), {'before': None, 'channel': None, 'limit': 5})),
    'memory_read': ({'record_doctype': 'Customer', 'record_name': 'C1', 'level': 'year', 'limit': 6},
                    [('relay_core.ai.contact_summary', 'period_rows', {'items': [], 'next': None, 'total': 0})],
                    ((None, 'Customer', 'C1', 'year', None, 6), {})),
    'business_lookup_types': ({}, [('relay_core.business_lookup', 'types', {'items': []})], ((), {})),
    'business_lookup': ({'business_type': 'Customer', 'filters': {'city': 'Madurai'}, 'limit': 3},
                        [('relay_core.business_lookup', 'search', {'items': []})], (('Customer', {'city': 'Madurai'}, '', 3), {})),
    'inbox_list': ({'mode': 'unread', 'query': 'ram'}, [('relay_core.inbox', 'directory', {'items': [], 'next': None, 'total': 0})],
                   ((), {'query': 'ram', 'after': None, 'starred': 0, 'folder': '', 'mode': 'unread', 'team': None,
                         'channel': None, 'business_type': None, 'limit': 30, 'with_total': 1})),
    'messages_list_unread': ({'limit': 5}, [('relay_core.inbox', 'directory', {'items': [{'name': CON, 'unread': 1}], 'next': None,
                                                                         'total': 1}),
                                            ('relay_core.api', 'messages', {'items': [{'name': MSG, 'direction': 'Incoming'}]})],
                             ((), {'mode': 'unread', 'channel': None, 'after': None, 'limit': 5, 'with_total': 1})),
    'messages_list': ({'contact': CON, 'limit': 3}, [('relay_core.api', 'messages', {'items': [], 'has_more': False, 'first': None,
                                                                                     'last': None, 'total': 0})],
                      ((CON,), {'before': None, 'channel': None, 'limit': 3, 'query': '', 'with_total': 1})),
    'messages_read_one': ({'message': MSG}, [('relay_core.api', 'message_context', {'contact': CON, 'items': [{'name': MSG}]}),
                                             ('relay_core.messaging', 'reply_window', {'open': True}),
                                             ('relay_core.identity', 'sender_user', {'channel': 'WhatsApp', 'linked_user': None})],
                          ((MSG,), {})),
    'reply_context': ({'contact': CON}, [('relay_core.reply_context', 'read',
                                          {'persona': None, 'messages': {'items': [{'name': MSG, 'direction': 'Incoming'}]},
                                           'last_incoming': {'name': MSG, 'channel': CH, 'sender_endpoint': '919800000001'}}),
                                         ('relay_core.ai.hand_over', 'is_chat_taken_over', False),
                                         ('relay_core.identity', 'sender_user', {'channel': 'WhatsApp', 'linked_user': None})],
                      ((CON, 20), {})),
    'chat_mark_read': ({'contact': CON, 'read': 1}, [('relay_core.message_reads', 'mark_chat', {})], ((), {'contact': CON, 'read': 1})),
    'chat_typing': ({'contact': CON, 'message': MSG}, [('relay_core.inbox', 'show_typing', {'ok': True, 'shown': True, 'channel': 'WhatsApp'})],
                    ((CON, True, MSG), {})),
    'message_feedback_add': ({'message': MSG, 'text': 'Too formal', 'request_key': 'k' * 16},
                             [('relay_core.message_feedback', 'add', {'name': 'RELAY-FBK-0000000001'})],
                             ((MSG, 'k' * 16), {'text': 'Too formal'})),
    'chat_comment_list': ({'contact': CON}, [('relay_core.collaboration', 'comments', {'items': [{'name': 'N1', 'can_edit': 1}], 'before': None})],
                          ((CON,), {'before': None})),
    'chat_options': ({'kind': 'team', 'query': 'sal'}, [('relay_core.teams', 'filter_options', [])], (('sal',), {})),
    'chat_automation_set': ({'contact': CON, 'paused': 1}, [('relay_core.automation.service', 'takeover', {})], ((CON, 1), {})),
    'saved_replies_list': ({'query': 'hours'}, [('relay_core.canned_replies', 'directory', {'items': [], 'next': None, 'can_configure': True})],
                           (('hours', None), {})),
    'sends_pending': ({'contact': CON}, [('relay_core.messaging', 'pending_messages', {'items': [{'action': 'RELAY-MA-0000000001'}], 'next': None})],
                      ((CON, None), {})),
    'persona_list': ({}, [('relay_core.ai.persona', 'directory', {'items': [], 'next': None})], ((), {})),
    'message_feedback_list': ({'message': MSG}, [('relay_core.message_feedback', 'read', {'items': []})], ((MSG,), {})),
    'chat_update': ({'contact': CON, 'starred': 1}, [('relay_core.inbox', 'update', {})], ((CON,), {'starred': 1, 'folder': None})),
    'chat_comment_add': ({'contact': CON, 'body': 'note', 'request_key': 'k' * 16}, [('relay_core.collaboration', 'add', {})],
                         ((CON, 'note', 'k' * 16), {'messages': None, 'mentions': None})),
    'chat_send_text': ({'message': MSG, 'text': 'Hi', 'request_key': KEY}, [('relay_core.messaging', 'send', {})],
                       ((MSG, 'text', {'text': 'Hi'}, KEY), {'quote': 1, 'via': None})),
    'chat_send_media': ({'number': '919876543210', 'channel': CH, 'media_url': 'https://x.test/a.pdf', 'media_type': 'document',
                         'request_key': KEY}, [('relay_core.messaging_api', 'send_media', {})],
                        (('919876543210', 'https://x.test/a.pdf', 'document'), {'caption': None, 'filename': None, 'key': KEY, 'channel': CH})),
    'chat_send_choices': ({'message': MSG, 'body': 'Which size?', 'choices': [{'id': 'size-m', 'title': 'M'}], 'request_key': KEY},
                          [('relay_core.messaging', 'send', {})],
                          ((MSG, 'choices', {'body': 'Which size?', 'choices': [{'label': 'M', 'value': 'size-m'}]}, KEY), {'quote': 1})),
    'chat_send_file': ({'message': MSG, 'filename': 'bill.pdf', 'content_base64': 'JVBERg==', 'media_type': 'document',
                        'request_key': KEY}, [('relay_core.attachments', 'upload', {'name': 'FILE-1'}), ('relay_core.messaging', 'send', {})],
                       ((MSG, 'bill.pdf', 'JVBERg=='), {})),
    'chat_send_other': ({'message': MSG, 'kind': 'reaction', 'data': {'emoji': 'ok'}, 'request_key': KEY},
                        [('relay_core.messaging', 'send', {})], ((MSG, 'reaction', {'emoji': 'ok'}, KEY), {})),
    'chat_send_template': ({'number': '919876543210', 'channel': CH, 'template': 'hello', 'language': 'en', 'request_key': KEY},
                           [('relay_core.messaging_api', 'send_template', {})],
                           (('919876543210', 'hello', 'en'), {'params': None, 'header_media_url': None, 'key': KEY,
                                                              'business_doctype': None, 'business_name': None, 'channel': CH})),
    'chat_send_email': ({'to': ['a@b.test'], 'subject': 'S', 'body': 'B', 'channel': CH, 'request_key': KEY},
                        [('relay_core.email', 'send', {})],
                        ((['a@b.test'], 'S', 'B'), {'cc': None, 'request_key': KEY, 'message': None, 'channel_name': CH})),
    'chat_send_telegram': ({'chat_id': -100, 'text': 't', 'channel': 'Bot', 'request_key': KEY}, [('relay_core.telegram', 'send', {})],
                           ((-100, 't'), {'reply_to': 0, 'message_thread_id': 0, 'request_key': KEY, 'channel': 'Bot'})),
    'chat_start': ({'contact': 'Ravi', 'channel': CH, 'business_doctype': 'Customer', 'business_name': 'C1', 'kind': 'template',
                    'template': {'name': 'hello', 'language': 'en'}, 'request_key': KEY},
                   [('relay_core.conversation_start', 'send_business', {})],
                   (('Ravi', CH, 'whatsapp', {'operation': 'templates.send', 'arguments': {'name': 'hello', 'language': 'en'}}, KEY,
                     'Customer', 'C1'), {})),
    'send_status': ({'batch': 'b-1'}, [('relay_core.messaging_api', 'send_status', {'results': []})], (('b-1',), {})),
    'send_retry': ({'message': MSG}, [('relay_core.messaging', 'retry', {})], ((), {'message': MSG})),
    'contacts_search': ({'query': 'ra'}, [('relay_core.api', 'contact_directory', {'items': []})],
                        (('ra',), {'after': None, 'business_type': None, 'business_name': None, 'limit': 30, 'with_total': 1})),
    'contacts_read': ({'contact': CON}, [('relay_core.api', 'contact_profile', {})], ((CON,), {})),
    'contacts_create': ({'name': 'Ravi', 'phone': '919876543210', 'channel': CH}, [('relay_core.contacts', 'create', {})],
                        (('Ravi', '919876543210', CH), {'links': None})),
    'contacts_set_links': ({'contact': 'Ravi', 'links': [{'doctype': 'Customer', 'name': 'C1'}]}, [('relay_core.contacts', 'set_links', {})],
                           (('Ravi', [{'doctype': 'Customer', 'name': 'C1'}]), {})),
    'contacts_set_primary': ({'contact': 'Ravi', 'doctype': 'Customer', 'name': 'C1'}, [('relay_core.contacts', 'set_primary', {})],
                             (('Ravi', 'Customer', 'C1'), {})),
    'tickets_list': ({'query': 'late', 'contact': CON}, [('relay_core.tickets', 'directory', {'items': [], 'next': None, 'total': 0}), *TICKET_NAMES],
                     ((), {'query': 'late', 'ticket_status': None, 'mine': None, 'contact': CON, 'after': None, 'limit': 30,
                           'with_total': 1})),
    'tickets_read': ({'name': 'TKT-00001'}, [('relay_core.tickets', 'read', {}), ('relay_core.tickets', 'transcript', {}),
                                             *TICKET_NAMES,
                                             ('relay_core.mcp_tools.tickets', 'activity', {'comments': []})], (('TKT-00001',), {})),
    'tickets_create': ({'subject': 'Late', 'messages': [MSG]}, [('relay_core.tickets', 'create', {})],
                       (('Late', [MSG]), {'brief': '', 'ticket_type': 'Other', 'assigned_to': ''})),
    'tickets_keep': ({'messages': [MSG], 'ticket': 'TKT-00001', 'need': 'Send the LR', 'request_key': KEY}, [('relay_core.ticket_problems', 'keep', {})],
                     (([MSG],), {'subject': '', 'need': 'Send the LR', 'facts': None, 'ticket_type': None, 'tags': None, 'brief': '', 'ticket': 'TKT-00001',
                                 'assigned_to': '', 'waiting_for': 'us', 'request_key': KEY})),
    'tickets_checked': ({'message': MSG}, [('relay_core.ticket_chat', 'checked', {})], ((MSG,), {})),
    'tickets_split': ({'name': 'TKT-00001', 'messages': [MSG], 'subject': 'LR is missing', 'request_key': KEY}, [('relay_core.ticket_problems', 'split', {})],
                      (('TKT-00001', [MSG], 'LR is missing', None, KEY), {})),
    'tickets_update': ({'name': 'TKT-00001', 'action': 'status', 'value': 'Closed'}, [('relay_core.tickets', 'update_status', {})],
                       (('TKT-00001', 'Closed'), {})),
    'tickets_overview': ({'period': '30d'}, [('relay_core.ticket_dashboard', 'metrics', {}), ('relay_core.ticket_dashboard', 'todo', {})],
                         (('30d', None, None), {})),
    'templates_list': ({'status': 'APPROVED'}, [('relay_core.whatsapp_templates', 'directory', {'data': [{'status': 'APPROVED'}, {'status': 'PENDING'}], 'sync': {'synced_at': None}})],
                       ((None,), {})),
    'templates_create': ({'channel': CH, 'name': 'order_ready', 'language': 'en', 'category': 'UTILITY',
                          'components': [{'type': 'BODY', 'text': 'Ready'}]}, [('relay_core.whatsapp', 'execute', {'id': '1'})],
                         (('templates.create', {'name': 'order_ready', 'language': 'en', 'category': 'UTILITY',
                                                'parameter_format': 'positional', 'components': [{'type': 'BODY', 'text': 'Ready'}]}),
                          {'channel': CH})),
    'templates_update': ({'channel': CH, 'id': '12', 'name': 'order_ready', 'components': [{'type': 'BODY', 'text': 'x'}]},
                         [('relay_core.whatsapp', 'execute', {})],
                         (('templates.update', {'id': '12', 'name': 'order_ready', 'components': [{'type': 'BODY', 'text': 'x'}]}),
                          {'channel': CH})),
    'templates_delete': ({'channel': CH, 'name': 'order_ready', 'confirm': True}, [('relay_core.whatsapp', 'execute', {})],
                         (('templates.delete', {'name': 'order_ready'}), {'channel': CH})),
    'templates_media_upload': ({'channel': CH, 'media_type': 'image', 'filename': 'a.png', 'content_base64': 'AA=='},
                               [('relay_core.template_media', 'upload', {'id': '9'}), ('relay_core.whatsapp', 'execute', {'handle': '4::h'})],
                               ((CH, 'image', 'a.png', 'AA=='), {})),
    'campaigns_list': ({'status': 'Draft'}, [('relay_core.campaigns', 'directory', {'items': []})],
                       ((), {'after': None, 'query': '', 'status': 'Draft', 'limit': 30, 'with_total': 1})),
    'campaigns_read': ({'name': 'Promo'}, [('relay_core.bulk_campaigns', 'read', {})], (('Promo',), {'after': None, 'status': None})),
    'campaigns_create': ({'title': 'Promo', 'channel': CH, 'rows': [{'phone': '91'}], 'template_name': 'hello', 'language': 'en'},
                         [('relay_core.bulk_campaigns', 'create_with_rows', {})],
                         (('Promo', [{'phone': '91'}]), {'message': None, 'template_name': 'hello', 'language': 'en', 'mapping': None,
                                                         'start': 0, 'channel': CH, 'reply_window_hours': 72})),
    'campaigns_append': ({'name': 'Promo', 'rows': [{'phone': '91'}]}, [('relay_core.bulk_campaigns', 'append_rows', {})],
                         (('Promo', [{'phone': '91'}]), {})),
    'campaigns_retry_failed': ({'name': 'Promo', 'confirm': True}, [('relay_core.bulk_campaigns', 'retry_failed', {})], (('Promo',), {})),
    'campaigns_set_flow': ({'name': 'Promo', 'flow': 'F1', 'buttons': {'Yes': 'done'}}, [('relay_core.campaign_flows', 'configure', {})],
                           (('Promo', 'F1', {'Yes': 'done'}), {})),
    'campaigns_change': ({'name': 'Promo', 'template_name': 'hello', 'language': 'en'}, [('relay_core.campaign_drafts', 'change', {})],
                         (('Promo',), {'title': None, 'template_name': 'hello', 'language': 'en', 'message': None, 'reply_window_hours': None})),
    'campaigns_set_rows': ({'name': 'Promo', 'rows': [{'phone': '91'}]}, [('relay_core.campaign_drafts', 'set_rows', {})],
                           (('Promo', [{'phone': '91'}]), {'mapping': None})),
    'campaigns_attention': ({'name': 'Promo', 'group': 'Answered late', 'after': 7}, [('relay_core.campaign_attention', 'people', {})],
                            (('Promo',), {'group': 'Answered late', 'after': 7})),
    'campaigns_done': ({'name': 'Promo', 'row': 2, 'done': False}, [('relay_core.campaign_attention', 'done', {})], (('Promo', 2), {'done': 0})),
    'campaigns_make_ticket': ({'name': 'Promo', 'row': 2}, [('relay_core.campaign_attention', 'make_ticket', {})], (('Promo', 2), {'subject': None})),
    'campaigns_send_again': ({'name': 'Promo', 'row': 2, 'expected_recipients': 1, 'sure': True, 'confirm': True},
                             [('relay_core.campaign_again', 'send', {})], (('Promo', 1), {'row': 2, 'sure': 1})),
    'flows_for_template': ({'channel': CH, 'template_name': 'hello', 'language': 'en'}, [('relay_core.campaign_flows', 'for_template', {})],
                           ((CH, 'hello', 'en'), {})),
    'flows_turn_on': ({'values': {'title': 'x'}, 'name': 'F1', 'remove_unused': True, 'confirm': True}, [('relay_core.flows.service', 'turn_on', {})],
                      (({'title': 'x'},), {'name': 'F1', 'remove_unused': 1})),
    'campaigns_answers': ({'name': 'Promo', 'outcome': 'Waiting', 'query': 'asha'}, [('relay_core.campaign_flow_report', 'report', {})],
                          (('Promo',), {'outcome': 'Waiting', 'variable': None, 'answer': None, 'query': 'asha', 'after': 0, 'late': False})),
    'campaigns_flow_control': ({'name': 'Promo', 'action': 'pause', 'confirm': True}, [('relay_core.campaign_flows', 'control', {})],
                               (('Promo', 'pause'), {})),
    'flows_guide': ({'example': 'balance_confirmation'}, [('relay_core.flows.examples', 'read', {}), ('relay_core.flows.examples', 'directory', [])],
                    (('balance_confirmation',), {})),
    'flows_try': ({'nodes': [{'id': 'a'}], 'moves': [{'answer': 'Yes'}, {'silence': True}]}, [('relay_core.flows.trial', 'run', {})],
                  (([{'id': 'a'}],), {'settings': None, 'moves': [{'answer': 'Yes'}, {'silence': True}], 'row': None})),
    'flows_list': ({}, [('relay_core.flows.service', 'directory', {})], ((), {'after': None, 'query': '', 'limit': 30, 'with_total': 1})),
    'flows_read': ({'name': 'F1'}, [('relay_core.flows.service', 'read', {})], (('F1',), {})),
    'flows_runs': ({'flow': 'F1'}, [('relay_core.flows.service', 'runs', {})], (('F1',), {'after': None, 'with_total': 1})),
    'flows_validate': ({'values': {'title': 'x'}}, [('relay_core.flows.service', 'validate_draft', {})], (({'title': 'x'},), {'name': None})),
    'flows_save': ({'values': {'title': 'x'}, 'request_key': KEY}, [('relay_core.flows.service', 'save', {})], (({'title': 'x'},), {'name': None})),
    'flows_publish': ({'name': 'F1', 'action': 'disable', 'confirm': True}, [('relay_core.flows.service', 'set_enabled', {})], (('F1', 0), {})),
    'events_list': ({'limit': 200}, [('relay_core.ai.events', 'directory', {'items': [], 'next': None})], ((None,), {'limit': 200, 'with_total': 1})),
    'events_read': ({'name': 'Fair-001'}, [('relay_core.ai.events', 'read', {})], (('Fair-001',), {})),
    'events_save': ({'values': EVENT, 'request_key': KEY}, [('relay_core.ai.events', 'save', {'name': 'Fair-001'})], ((EVENT, None), {})),
    'events_attach': ({'name': 'Fair-001', 'url': 'https://example.test/catalog', 'request_key': KEY},
                      [('relay_core.ai.events', 'attach', {})],
                      (('Fair-001',), {'url': 'https://example.test/catalog', 'note': None, 'filename': None, 'content_base64': None})),
    'events_status': ({'name': 'Fair-001'}, [('relay_core.mcp_tools.ai', 'record', {'memory_status': 'Pending', 'memory_build': None})],
                      None),
    'knowledge_list': ({}, [('relay_core.ai.knowledge', 'directory', {'items': [], 'next': None})], ((None,), {'limit': 30, 'with_total': 1})),
    'knowledge_read': ({'name': 'RELAY-KB-0000000001'}, [('relay_core.mcp_tools.ai', 'record', {})], None),
    'knowledge_save': ({'values': {'title': 'Returns', 'instructions': 'Accept returns within 7 days.'}, 'request_key': KEY},
                       [('relay_core.ai.knowledge', 'save', {'name': 'RELAY-KB-0000000001'})],
                       (({'title': 'Returns', 'instructions': 'Accept returns within 7 days.'}, None), {})),
    'persona_read': ({'company': 'Example Co', 'audience': 'Customer'}, [('relay_core.ai.persona', 'find', {'persona_name': 'Mira'}),
                                                 ('relay_core.mcp_tools.ai', 'require_access', None)], None),
    'persona_save': ({'values': {'persona_name': 'Mira', 'instructions': 'Warm and short.'}, 'request_key': KEY},
                     [('relay_core.ai.persona', 'save', {'name': 'RELAY-PER-0000000001'})],
                     (({'persona_name': 'Mira', 'instructions': 'Warm and short.'}, None), {})),
    'skills_list': ({}, [('relay_core.ai.configuration', 'directory', {'items': [{'allowed_tools': '[{"capability": "orders"}]'}],
                                                                       'next': None})], ((None,), {'limit': 30, 'with_total': 1})),
    'skills_read': ({'name': 'Orders-001'}, [('relay_core.mcp_tools.ai', 'record', {'allowed_tools': '[]', 'allowed_actions': None})], None),
    'skills_options': ({'kind': 'report', 'business_doctype': 'Customer'}, [('relay_core.ai.configuration', 'editor_options', {'items': []})],
                       (('report',), {'query': '', 'doctype': None, 'business_doctype': 'Customer', 'action': None, 'skill': None})),
    'skills_validate': ({'values': {'title': 'Orders', 'allowed_tools': [{'capability': 'orders'}]}},
                        [('relay_core.ai.configuration', 'validate_draft', {'valid': True, 'problems': []})],
                        (({'title': 'Orders', 'allowed_tools': '[{"capability": "orders"}]'}, None), {})),
    'skills_save': ({'values': SKILL, 'request_key': KEY}, [('relay_core.ai.configuration', 'save', {'name': 'Orders-001'})],
                    ((SKILL, None), {})),
}
COVERED_ELSEWHERE = {'campaigns_validate', 'campaigns_control', 'chat_claim', 'chat_release', 'changes_since', 'activity_log',
                     'messages_media_read', 'messages_document_read', 'app_tools_list', 'app_tool_call', 'app_tools_run_code',
                     'app_tool_send_file', 'chat_send_staff_file', 'chat_send_update_template', 'chat_assign', 'reports_activity'}


def run_case(name, arguments, targets):
    mocks = []
    with patch.object(coordination, 'with_actors', side_effect=lambda rows: rows), \
            patch.object(coordination, 'active_claim', return_value=None), patch('relay_core.ai_features.is_enabled', return_value=True):
        patches = []
        for module, function, value in targets:
            mock = Mock(return_value=value)
            patches.append(patch.object(importlib.import_module(module), function, mock))
            mocks.append(mock)
        for item in patches:
            item.start()
        try:
            result = registry.TOOLS[name].handler(**arguments)
        finally:
            for item in patches:
                item.stop()
    return result, mocks


def setUpModule():
    """Every user in these tests holds a Relay writer role and is not a scoped agent."""
    for role in (patch.object(frappe, 'session', SimpleNamespace(user='agent@example.test')),
                 patch('relay_core.permissions.can_write', return_value=True),
                 patch('relay_core.ticket_settings.fallback_type', return_value='Other'),
                 patch('relay_core.permissions.is_template_manager', return_value=False),
                 patch('relay_core.mcp_tools.scope.is_scoped_agent', return_value=False),
                 patch('relay_core.mcp_tools.send.email_source', return_value=None),
                 patch('relay_core.mcp_tools.inbox.skills_of', return_value=[]),
                 patch('relay_core.mcp_tools.inbox.tickets_of', return_value={'tickets': []}),
                 patch('relay_core.mcp_tools.inbox.reachable', return_value=[]),
                 patch('relay_core.mcp_tools.contacts.with_chats', side_effect=lambda rows: rows),
                 patch('relay_core.mcp_tools.contacts.endpoints_of', return_value=[])):
        role.start()
        unittest.addModuleCleanup(role.stop)


class RegistryTests(unittest.TestCase):
    def test_every_listed_tool_is_documented_and_safe_by_class(self):
        for entry in registry.listed():
            self.assertRegex(entry.name, registry.NAME)
            self.assertIn(entry.safety, (READ, WRITE, SEND))
            for key, _ in registry.DOC_PARTS:
                self.assertTrue(entry.doc.get(key), f'{entry.name} lacks {key}')
            self.assertFalse(entry.schema['additionalProperties'])
            self.assertTrue(set(entry.schema['required']) <= set(entry.schema['properties']), entry.name)
            self.assertIn('Use when:', entry.description)
            self.assertEqual(entry.annotations['readOnlyHint'], entry.safety == READ)

    def test_every_customer_send_requires_a_request_key_or_confirm(self):
        # Template create/update are Meta reviews, retry has its own key, campaign control checks confirm per action.
        exempt = {'templates_create', 'templates_update', 'send_retry', 'campaigns_control'}
        for entry in registry.listed():
            if entry.safety == SEND and entry.name not in exempt:
                self.assertTrue({'request_key', 'confirm'} & set(entry.schema['required']), entry.name)

    def test_chat_tools_take_after_message(self):
        chat = {entry.name for entry in registry.listed() if entry.chat}
        self.assertEqual(chat, {'chat_send_text', 'chat_send_media', 'chat_send_choices', 'chat_send_file', 'chat_send_other',
                                'chat_send_template', 'chat_send_email', 'chat_send_telegram', 'chat_start', 'send_retry',
                                'app_tool_send_file', 'chat_send_staff_file', 'chat_send_update_template'})
        for name in chat:
            self.assertIn('after_message', registry.TOOLS[name].schema['properties'])

    def test_no_hub_only_or_settings_write_function_is_exposed(self):
        import re

        from relay_core.mcp_tools import legacy
        hub_only = re.compile(r'relay_core(\.| import )(' + '|'.join(HUB_ONLY) + r')\b|save_connection|save_feature')
        for area in ('account', 'ai', 'campaigns', 'chats', 'contacts', 'flows', 'inbox', 'send', 'templates', 'tickets'):
            self.assertIsNone(hub_only.search(Path(f'relay_core/mcp_tools/{area}.py').read_text()), area)
        self.assertFalse({module for module, _ in legacy.TARGETS.values()} & {'relay_core.' + word for word in HUB_ONLY})

    def test_legacy_names_still_resolve_but_are_not_listed(self):
        listed = {entry.name for entry in registry.listed()}
        for name in ('relay.messaging.send', 'relay.whatsapp.send_text', 'relay.campaigns.create', 'relay.flows.generate'):
            self.assertIsNotNone(registry.find(name))
            self.assertNotIn(name, listed)

    def test_every_listed_tool_has_a_unit_case(self):
        self.assertEqual(set(CASES) | COVERED_ELSEWHERE, {entry.name for entry in registry.listed()})


class SchemaTests(unittest.TestCase):
    def test_sample_arguments_are_accepted(self):
        for name, (arguments, _, _) in CASES.items():
            self.assertIsNone(check(registry.TOOLS[name].schema, arguments), name)

    def test_unknown_field_wrong_enum_and_type_are_rejected(self):
        schema = registry.TOOLS['inbox_list'].schema
        self.assertIn('unknown field', check(schema, {'ignore_permissions': 1}))
        self.assertIn('must be one of', check(schema, {'mode': 'everything'}))
        self.assertIn('must be integer', check(schema, {'starred': True}))
        self.assertIn('invalid format', check(registry.TOOLS['messages_list'].schema, {'contact': 'frappe.db.sql'}))

    def test_memory_read_takes_a_chat_or_a_record_a_known_level_and_at_most_twelve_rows(self):
        schema = registry.TOOLS['memory_read'].schema
        record = {'record_doctype': 'Customer', 'record_name': 'C1'}
        for arguments in (record, {'contact': CON}, {'contact': CON, 'level': 'day', 'before': '2026-11-01'}):
            self.assertIsNone(check(schema, arguments))
        self.assertIn('must be one of', check(schema, {**record, 'level': 'hour'}))
        self.assertIn('12', check(schema, {**record, 'limit': 13}))
        self.assertIn('invalid format', check(schema, {'contact': 'frappe.db.sql'}))
        self.assertIn('invalid format', check(schema, {'contact': CON, 'before': 'last month'}))
        self.assertEqual(registry.TOOLS['memory_read'].safety, READ)

    def test_memory_read_defaults_to_six_month_rows_and_denies_an_unreadable_chat(self):
        import frappe
        page = {'items': [], 'next': None, 'total': 0}
        with patch('relay_core.ai.contact_summary.period_rows', return_value=page) as rows:
            self.assertEqual(registry.TOOLS['memory_read'].handler(contact=CON), page)
        rows.assert_called_once_with(CON, None, None, 'month', None, 6)
        with patch('relay_core.ai.contact_summary.period_rows', side_effect=frappe.PermissionError), \
                patch.object(frappe, 'log_error'):
            result = registry.call('memory_read', {'contact': CON})
        self.assertTrue(result['isError'])
        self.assertTrue(result['content'][0]['text'].startswith('Not permitted'))

    def test_sends_refuse_missing_or_short_request_key(self):
        schema = registry.TOOLS['chat_send_text'].schema
        self.assertIn('request_key is required', check(schema, {'message': MSG, 'text': 'Hi'}))
        self.assertIn('invalid format', check(schema, {'message': MSG, 'text': 'Hi', 'request_key': 'short'}))

    def test_confirm_must_be_literal_true(self):
        schema = registry.TOOLS['templates_delete'].schema
        for value in ('true', 1, False):
            self.assertIn('must be true', check(schema, {'channel': CH, 'name': 'x', 'confirm': value}))
        self.assertIn('confirm is required', check(schema, {'channel': CH, 'name': 'x'}))


class WrappedCallTests(unittest.TestCase):
    def test_each_tool_calls_its_core_function_with_the_arguments(self):
        for name, (arguments, targets, expected) in CASES.items():
            with self.subTest(tool=name):
                result, mocks = run_case(name, arguments, targets)
                for mock in mocks:
                    mock.assert_called_once()
                if expected:
                    self.assertEqual((mocks[0].call_args.args, mocks[0].call_args.kwargs), expected)
                self.assertIsNotNone(result)

    def test_settings_read_names_the_signed_in_user(self):
        result, _ = run_case('settings_read', *CASES['settings_read'][:2])
        self.assertEqual(result['user'], 'agent@example.test')

    def test_tickets_create_passes_the_assignee_to_core_validation(self):
        arguments = {'subject': 'Late', 'messages': [MSG], 'assigned_to': 'agent@example.test'}
        self.assertIsNone(check(registry.TOOLS['tickets_create'].schema, arguments))
        self.assertIsNotNone(check(registry.TOOLS['tickets_create'].schema, {**arguments, 'assigned_to': 'agent'}))
        _, (target,) = run_case('tickets_create', arguments, [('relay_core.tickets', 'create', {})])
        self.assertEqual(target.call_args.kwargs['assigned_to'], 'agent@example.test')
        with patch('relay_core.tickets.create', side_effect=PermissionError('The agent cannot reach the business record')):
            with self.assertRaises(PermissionError):
                registry.TOOLS['tickets_create'].handler(**arguments)

    def test_tickets_update_sets_the_type_and_needs_a_value(self):
        result, (target,) = run_case('tickets_update', {'name': 'TKT-00001', 'action': 'type', 'value': 'General'},
                                     [('relay_core.tickets', 'update_type', {'ticket_type': 'General'})])
        self.assertEqual(target.call_args.args, ('TKT-00001', 'General'))
        self.assertEqual(result, {'ticket_type': 'General'})
        with self.assertRaises(registry.ToolError):
            registry.TOOLS['tickets_update'].handler(name='TKT-00001', action='type')

    def test_tickets_update_sets_tags_need_and_messages(self):
        update = registry.TOOLS['tickets_update'].handler
        for action, value, function, expected in (
                ('tags', '["Urgent"]', 'update_tags', (('TKT-00001', '["Urgent"]'), {})),
                ('need', '{"need": "Send the LR", "facts": ["Bill 12"]}', 'update_need', (('TKT-00001',), {'need': 'Send the LR', 'facts': ['Bill 12']})),
                ('need', '{"need": "Send the LR"}', 'update_need', (('TKT-00001',), {'need': 'Send the LR'})),
                ('messages', f'["{MSG}"]', 'add_messages', (('TKT-00001', f'["{MSG}"]'), {}))):
            with self.subTest(action=action, value=value), patch(f'relay_core.ticket_problems.{function}') as target:
                update(name='TKT-00001', action=action, value=value)
                self.assertEqual((target.call_args.args, target.call_args.kwargs), expected)
        for value in ('', 'Send the LR', '["x"]', '{"facts": []}', '{"need": "x", "owner": "y"}'):
            with self.subTest(value=value), self.assertRaises(registry.ToolError):
                update(name='TKT-00001', action='need', value=value)

    def test_an_agent_that_answers_customers_sees_no_fact_of_an_internal_note(self):
        row = {'name': 'TKT-00001', 'ticket_status': 'Closed', 'facts': [{'text': 'Bill 12', 'note': False}, {'text': 'He always complains', 'note': True}]}
        page = [('relay_core.tickets', 'directory', {'items': [row], 'next': None, 'total': 1}), ('relay_core.ticket_settings', 'types_for_ai', []),
                ('relay_core.ticket_settings', 'tag_names', []), ('relay_core.ticket_settings', 'type_names', []),
                ('relay_core.ticket_settings', 'status_names', [{'name': 'Closed', 'state': 'Closed'}])]
        for scoped, count in ((True, 1), (False, 2)):
            with self.subTest(scoped=scoped), patch('relay_core.mcp_tools.scope.is_scoped_agent', return_value=scoped):
                result, _ = run_case('tickets_list', {}, page)
                self.assertEqual((len(result['items'][0]['facts']), result['items'][0]['closed']), (count, True))

    def test_tickets_list_filters_by_type_and_tags(self):
        page = {'items': [], 'next': None, 'total': 0}
        _, (target, *_) = run_case('tickets_list', {'ticket_type': ['Order'], 'tags': ['Urgent', 'VIP']}, [('relay_core.tickets', 'directory', page), *TICKET_NAMES])
        self.assertEqual((target.call_args.kwargs['ticket_type'], target.call_args.kwargs['tags']), (['Order'], ['Urgent', 'VIP']))

    def test_tickets_list_filters_by_who_waits_for_an_answer(self):
        page = {'items': [], 'next': None, 'total': 0}
        _, (target, *_) = run_case('tickets_list', {'reply': 'needed'}, [('relay_core.tickets', 'directory', page), *TICKET_NAMES])
        self.assertEqual(target.call_args.kwargs['reply'], 'needed')
        self.assertIn('must be one of', check(registry.TOOLS['tickets_list'].schema, {'reply': 'late'}))

    def test_tickets_update_mentions_colleagues_in_a_comment_only_and_reopens(self):
        comment = {'name': 'TKT-00001', 'action': 'comment', 'value': 'Same as TKT-00042', 'mentions': ['b@example.test']}
        self.assertIsNone(check(registry.TOOLS['tickets_update'].schema, comment))
        self.assertIsNotNone(check(registry.TOOLS['tickets_update'].schema, {**comment, 'mentions': ['Bala']}))
        _, (target,) = run_case('tickets_update', comment, [('relay_core.ticket_tags', 'add_comment', [])])
        target.assert_called_once_with('TKT-00001', 'Same as TKT-00042', mentions=['b@example.test'])
        with self.assertRaises(registry.ToolError):
            registry.TOOLS['tickets_update'].handler(name='TKT-00001', action='close', mentions=['b@example.test'])
        _, (target,) = run_case('tickets_update', {'name': 'TKT-00001', 'action': 'take'}, [('relay_core.tickets', 'take', {})])
        target.assert_called_once_with('TKT-00001')
        _, (_, target) = run_case('tickets_update', {'name': 'TKT-00001', 'action': 'reopen'},
                                  [('relay_core.ticket_settings', 'status_of', 'Open'), ('relay_core.tickets', 'update_status', {})])
        target.assert_called_once_with('TKT-00001', 'Open')

    def test_an_ai_that_answers_customers_never_becomes_the_owner_of_a_ticket(self):
        with patch('relay_core.mcp_tools.scope.is_scoped_agent', return_value=True), patch('relay_core.tickets.take') as take:
            with self.assertRaisesRegex(registry.ToolError, 'belongs to a person'):
                registry.TOOLS['tickets_update'].handler(name='TKT-00001', action='take')
            take.assert_not_called()

    def test_assigning_without_a_value_removes_the_owner_and_a_new_ticket_takes_a_request_key(self):
        _, (target,) = run_case('tickets_update', {'name': 'TKT-00001', 'action': 'assign'}, [('relay_core.tickets', 'assign', {})])
        target.assert_called_once_with('TKT-00001', '')
        self.assertIn('removes the owner', registry.TOOLS['tickets_update'].schema['properties']['value']['description'])
        self.assertTrue(registry.TOOLS['tickets_create'].once)
        self.assertIn('request_key', registry.TOOLS['tickets_create'].schema['properties'])
        _, (target,) = run_case('tickets_create', {'subject': 'Late', 'messages': [MSG], 'request_key': 'late-0001'}, [('relay_core.tickets', 'create', {})])
        self.assertEqual(target.call_args.kwargs['request_key'], 'late-0001')

    def test_ticket_activity_names_the_mentioned_tickets_and_hides_the_teams_side_from_a_scoped_agent(self):
        from relay_core.mcp_tools import tickets
        chat = {'messages': [{'message': str(index)} for index in range(40)], 'more': False, 'history': [{'field': 'assigned_to'}], 'waiting_since': None}
        notes = [{'body': 'See TKT-00042 and TKT-00001, TKT-00042 again'}]
        with patch('relay_core.ticket_chat.read', return_value=chat), patch('relay_core.ticket_tags.comments', return_value=notes) as comments, \
                patch('relay_core.ticket_refs.readable', return_value=[{'name': 'TKT-00042'}]) as readable, \
                patch('relay_core.mcp_tools.scope.is_scoped_agent', return_value=False) as scoped:
            result = tickets.activity('TKT-00001')
            readable.assert_called_once_with(['TKT-00042'])
            self.assertEqual(result['mentioned_tickets'], [{'name': 'TKT-00042'}])
            self.assertEqual((len(result['conversation']['messages']), result['conversation']['more']), (30, True))
            comments.reset_mock()
            scoped.return_value = True
            result = tickets.activity('TKT-00001')
            self.assertEqual(list(result), ['conversation'])
            self.assertNotIn('history', result['conversation'])
            comments.assert_not_called()

    def test_list_tools_take_a_page_limit_up_to_200_and_return_the_total(self):
        cases = (('tickets_list', {'limit': 150}, 'relay_core.tickets', 'directory',
                  {'items': [], 'next': {'after': 'TKT-00001'}, 'total': 420, 'group_fields': []}),
                 ('messages_list', {'contact': CON, 'limit': 200}, 'relay_core.api', 'messages',
                  {'items': [], 'has_more': True, 'first': None, 'last': None, 'total': 900}),
                 ('inbox_list', {'limit': 200}, 'relay_core.inbox', 'directory', {'items': [], 'next': None, 'total': 7}))
        for name, arguments, module, function, page in cases:
            with self.subTest(tool=name):
                result, (target, *_) = run_case(name, arguments, [(module, function, page), *(TICKET_NAMES if name == 'tickets_list' else ())])
                self.assertEqual((target.call_args.kwargs['limit'], target.call_args.kwargs['with_total']), (arguments['limit'], 1))
                self.assertEqual(result['total'], page['total'])
                schema = registry.TOOLS[name].schema
                self.assertIsNone(check(schema, arguments))
                self.assertIsNotNone(check(schema, {**arguments, 'limit': 201}))

    def test_every_paged_list_tool_asks_for_and_returns_the_total(self):
        cases = (('contacts_search', {'limit': 120}, 'relay_core.api', 'contact_directory'),
                 ('records_list', {'doctype': 'Customer', 'limit': 120}, 'relay_core.business_inbox', 'records'),
                 ('campaigns_list', {'limit': 120}, 'relay_core.campaigns', 'directory'),
                 ('flows_list', {'limit': 120}, 'relay_core.flows.service', 'directory'),
                 ('flows_runs', {'flow': 'F1'}, 'relay_core.flows.service', 'runs'),
                 ('events_list', {'limit': 120}, 'relay_core.ai.events', 'directory'),
                 ('knowledge_list', {'limit': 120}, 'relay_core.ai.knowledge', 'directory'),
                 ('skills_list', {'limit': 120}, 'relay_core.ai.configuration', 'directory'),
                 ('messages_list_unread', {}, 'relay_core.inbox', 'directory'))
        for name, arguments, module, function in cases:
            with self.subTest(tool=name):
                result, (target,) = run_case(name, arguments, [(module, function, {'items': [], 'next': 'X-2', 'total': 345})])
                self.assertEqual(target.call_args.kwargs['with_total'], 1)
                self.assertEqual(target.call_args.kwargs.get('limit', 120), arguments.get('limit', 20 if name == 'messages_list_unread' else 120))
                self.assertEqual((result['next'], result['total']), ('X-2', 345))
                self.assertIn('total', registry.TOOLS[name].doc['returns'])

    def test_template_upload_returns_the_send_id_and_the_sample_handle(self):
        result, mocks = run_case('templates_media_upload', *CASES['templates_media_upload'][:2])
        self.assertEqual(result, {'id': '9', 'handle': '4::h'})
        self.assertEqual(mocks[1].call_args.args[0], 'templates.media_upload')
        self.assertEqual(mocks[1].call_args.kwargs, {'channel': CH})

    def test_template_status_filter_and_unread_grouping(self):
        result, _ = run_case('templates_list', *CASES['templates_list'][:2])
        self.assertEqual(result['data'], [{'status': 'APPROVED'}])
        self.assertIn('Not synced', result['sync']['note'])
        result, mocks = run_case('messages_list_unread', *CASES['messages_list_unread'][:2])
        self.assertEqual(result['chats'][0]['messages'], [{'name': MSG, 'direction': 'Incoming', 'channel_type': None}])
        self.assertEqual(mocks[1].call_args.kwargs['limit'], 1)

    def test_tool_errors_are_specific_and_safe(self):
        import frappe
        with patch('relay_core.messaging.send', side_effect=frappe.ValidationError('Outside the 24-hour reply window')), \
                patch.object(coordination, 'run', side_effect=lambda entry, arguments: entry.handler(**arguments)):
            result = registry.call('chat_send_text', {'message': MSG, 'text': 'Hi', 'request_key': KEY})
        self.assertTrue(result['isError'])
        self.assertTrue(result['content'][0]['text'].startswith('Outside the 24-hour reply window. Next: '))
        with patch('relay_core.api.contact_profile', side_effect=frappe.PermissionError), patch.object(frappe, 'log_error'):
            self.assertTrue(registry.call('contacts_read', {'contact': CON})['content'][0]['text'].startswith('Not permitted'))
        with patch('relay_core.api.contact_profile', side_effect=RuntimeError('secret-token-xyz')), patch.object(frappe, 'log_error'):
            text = registry.call('contacts_read', {'contact': CON})['content'][0]['text']
        self.assertNotIn('secret-token-xyz', text)
        self.assertIn('unknown field', registry.call('contacts_read', {'contact': CON, 'x': 1})['content'][0]['text'])

    def test_chat_start_needs_the_argument_of_its_kind(self):
        with patch.object(coordination, 'run', side_effect=lambda entry, arguments: entry.handler(**arguments)):
            result = registry.call('chat_start', {'contact': 'Ravi', 'channel': CH, 'business_doctype': 'Customer',
                                                  'business_name': 'C1', 'kind': 'text', 'request_key': KEY})
        self.assertEqual(result['content'][0]['text'], 'kind text needs the text argument')


class Row(dict):
    __getattr__ = dict.get


class TypingTests(unittest.TestCase):
    SHOWN = {'ok': True, 'shown': True, 'channel': 'WhatsApp'}

    def test_typing_defaults_to_the_newest_incoming_message(self):
        with patch('relay_core.permissions.readable_contact') as readable, \
                patch('relay_core.timeline.newest', return_value=Row(name=MSG)) as newest, \
                patch('relay_core.inbox.show_typing', return_value=self.SHOWN) as show:
            self.assertEqual(registry.TOOLS['chat_typing'].handler(contact=CON), self.SHOWN)
        readable.assert_called_once_with(CON)
        newest.assert_called_once_with({'relay_contact': CON, 'direction': 'Incoming'})
        show.assert_called_once_with(CON, True, MSG)

    def test_typing_without_an_incoming_message_only_marks_staff_presence(self):
        with patch('relay_core.permissions.readable_contact'), patch('relay_core.timeline.newest', return_value=None), \
                patch('relay_core.inbox.show_typing', return_value={'ok': True, 'shown': False, 'channel': None}) as show:
            registry.TOOLS['chat_typing'].handler(contact=CON)
        show.assert_called_once_with(CON, True, None)

    def test_typing_is_denied_for_an_unreadable_chat(self):
        import frappe
        with patch('relay_core.permissions.readable_contact', side_effect=frappe.PermissionError), \
                patch('relay_core.inbox.show_typing') as show, patch.object(frappe, 'log_error'):
            result = registry.call('chat_typing', {'contact': CON})
        self.assertTrue(result['isError'])
        self.assertTrue(result['content'][0]['text'].startswith('Not permitted'))
        show.assert_not_called()

    def test_claim_shows_typing_once_and_survives_a_typing_failure(self):
        import frappe
        from relay_core.mcp_tools import chats
        claim = {'contact': CON, 'claimed_by': 'agent', 'until': 'T', 'ai_paused': True}
        for failure in (None, RuntimeError('hub down')):
            with self.subTest(failure=failure), patch.object(coordination, 'claim_chat', return_value=claim), \
                    patch.object(chats, 'show_typing', side_effect=failure) as show, patch.object(frappe, 'log_error') as log:
                self.assertEqual(chats.chat_claim(CON, 5), claim)
            show.assert_called_once_with(CON)
            self.assertEqual(log.call_count, 1 if failure else 0)

    def test_claim_with_typing_false_skips_the_indicator(self):
        from relay_core.mcp_tools import chats
        with patch.object(coordination, 'claim_chat', return_value={'contact': CON}), patch.object(chats, 'show_typing') as show:
            chats.chat_claim(CON, 5, typing=False)
        show.assert_not_called()
        self.assertIsNone(check(registry.TOOLS['chat_claim'].schema, {'contact': CON, 'minutes': 5, 'typing': False}))


class ChoiceSendTests(unittest.TestCase):
    def prepared(self, count, button=None):
        from relay_core import messaging
        source = Mock(sender_endpoint='919876543210', provider_id='wamid.1')
        arguments = {'message': MSG, 'body': 'Pick one', 'request_key': KEY,
                     'choices': [{'id': f'c{index}', 'title': f'Choice {index}'} for index in range(count)],
                     **({'button': button} if button else {})}
        with patch.object(messaging, 'send', Mock(return_value={})) as send:
            registry.TOOLS['chat_send_choices'].handler(**arguments)
        _, kind, data, _ = send.call_args.args
        return messaging.prepare_choices(source, Mock(channel='WhatsApp'), {'provider': 'WhatsApp'}, data)[1]['interactive']

    def test_up_to_three_choices_go_as_buttons_with_their_ids(self):
        interactive = self.prepared(3)
        self.assertEqual(interactive['type'], 'button')
        self.assertEqual(interactive['action']['buttons'][2], {'type': 'reply', 'reply': {'id': 'c2', 'title': 'Choice 2'}})

    def test_four_to_ten_choices_go_as_a_list_with_the_button_label(self):
        interactive = self.prepared(10, button='Sizes')
        self.assertEqual((interactive['type'], interactive['action']['button']), ('list', 'Sizes'))
        self.assertEqual(len(interactive['action']['sections'][0]['rows']), 10)

    def test_more_than_ten_choices_or_a_long_label_are_refused(self):
        too_many = {'message': MSG, 'body': 'x', 'request_key': KEY, 'choices': [{'id': str(i), 'title': str(i)} for i in range(11)]}
        self.assertIn('1-10 items', check(registry.TOOLS['chat_send_choices'].schema, too_many))
        long_title = dict(too_many, choices=[{'id': 'a', 'title': 'x' * 73}])
        self.assertIn('at most 72', check(registry.TOOLS['chat_send_choices'].schema, long_title))


class FileSendTests(unittest.TestCase):
    ARGUMENTS = {'filename': 'bill.pdf', 'content_base64': 'JVBERg==', 'media_type': 'document', 'request_key': KEY}

    def send(self, **arguments):
        with patch('relay_core.attachments.upload', return_value={'name': 'FILE-1'}) as upload, \
                patch('relay_core.messaging.send', return_value={'status': 'Sent'}) as send:
            registry.TOOLS['chat_send_file'].handler(**{**self.ARGUMENTS, **arguments})
        return upload, send

    def test_a_reply_sends_the_uploaded_file_as_its_kind(self):
        upload, send = self.send(message=MSG, caption='Your bill', media_type='image', filename='bill.jpg',
                                 mime_type='image/jpeg')
        upload.assert_called_once_with(MSG, 'bill.jpg', 'JVBERg==')
        self.assertEqual(send.call_args.args, (MSG, 'photo', {'attachment': 'FILE-1', 'caption': 'Your bill'}, KEY))
        self.assertEqual(send.call_args.kwargs, {'quote': 1})

    def test_a_number_on_a_channel_sends_from_its_newest_message_without_a_quote(self):
        with patch('relay_core.messaging_api.endpoint_key', return_value='k') as key, \
                patch('frappe.db', Mock(get_value=Mock(return_value=CON))), \
                patch('relay_core.timeline.newest', return_value={'name': MSG}) as newest:
            _, send = self.send(number='+919876543210', channel=CH)
        key.assert_called_once_with(CH, '919876543210')
        newest.assert_called_once_with({'relay_contact': CON, 'channel': CH})
        self.assertEqual(send.call_args.args, (MSG, 'document', {'attachment': 'FILE-1'}, KEY))
        self.assertEqual(send.call_args.kwargs, {'quote': 0})

    def test_a_number_without_a_chat_and_bad_arguments_are_refused(self):
        from relay_core.mcp_tools.registry import ToolError
        with patch('frappe.db', Mock(get_value=Mock(return_value=None))):
            with self.assertRaisesRegex(ToolError, 'no chat on this channel'):
                self.send(number='919876543210', channel=CH)
        for arguments in ({}, {'message': MSG, 'number': '919876543210', 'channel': CH}, {'number': '919876543210'}):
            with self.subTest(arguments=arguments), self.assertRaisesRegex(ToolError, 'Give message, or number with channel'):
                self.send(**arguments)
        with self.assertRaisesRegex(ToolError, 'mime_type does not match'):
            self.send(message=MSG, mime_type='image/png')

    def test_the_file_size_is_capped_in_the_schema_and_large_requests_are_allowed(self):
        entry = registry.TOOLS['chat_send_file']
        self.assertTrue(entry.large)
        self.assertEqual(entry.schema['properties']['content_base64']['maxLength'], 6_990_508)
        self.assertIn('at most', check(entry.schema, dict(self.ARGUMENTS, message=MSG, content_base64='A' * 6_990_512)))


class CampaignCreateTests(unittest.TestCase):
    ARGUMENTS = {'title': 'Promo', 'channel': CH, 'rows': [{'phone': '91'}], 'template_name': 'hello', 'language': 'en'}

    def test_a_request_key_is_optional_and_stays_out_of_the_campaign(self):
        entry = registry.TOOLS['campaigns_create']
        self.assertTrue(entry.once)
        self.assertEqual(entry.schema['required'], ['title', 'channel', 'rows'])
        with patch('relay_core.bulk_campaigns.create_with_rows', return_value={}) as create:
            entry.handler(**self.ARGUMENTS, request_key=KEY)
        self.assertNotIn('request_key', create.call_args.kwargs)

    def test_a_create_at_the_same_moment_says_that_the_title_exists(self):
        handler = registry.TOOLS['campaigns_create'].handler
        database = Mock()
        with patch('relay_core.bulk_campaigns.create_with_rows', side_effect=frappe.QueryDeadlockError), patch('frappe.db', database):
            with self.assertRaisesRegex(registry.ToolError, 'already exists'):
                handler(**self.ARGUMENTS)
            database.rollback.assert_called_once()
            database.exists.return_value = None
            with self.assertRaises(frappe.QueryDeadlockError):  # Another conflict keeps its own way.
                handler(**self.ARGUMENTS)


class CampaignGuardTests(unittest.TestCase):
    def setUp(self):
        import relay_core.bulk_campaigns as bulk
        draft = {'name': 'Promo', 'status': 'Draft', 'operation': 'templates.send', 'validated': True, 'last_error': '',
                 'counts': {'total': 12, 'skipped': 2}, 'issues': [], 'error_rows': []}
        self.control = Mock(return_value={'status': 'Running'})
        self.patches = [patch.object(bulk, 'read', Mock(return_value=draft)), patch.object(bulk, 'window', Mock()),
                        patch('relay_core.bulk_updates.live_counts', return_value={'total': 10, 'skipped': 2}),
                        patch.object(bulk, 'control', self.control)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    def handler(self, **arguments):
        return registry.TOOLS['campaigns_control'].handler(name='Promo', **arguments)

    def test_validate_reports_the_sendable_count(self):
        result = registry.TOOLS['campaigns_validate'].handler(name='Promo')
        self.assertEqual((result['recipients'], result['ready'], result['window']), (10, True, None))

    def test_start_needs_confirm_and_the_validated_count(self):
        with self.assertRaisesRegex(registry.ToolError, 'confirm'):
            self.handler(action='start', expected_recipients=10)
        with self.assertRaisesRegex(registry.ToolError, 'now has 10 recipients'):
            self.handler(action='start', confirm=True, expected_recipients=11)
        with self.assertRaisesRegex(registry.ToolError, 'Pass expected_recipients: 10'):
            self.handler(action='start', confirm=True)
        self.control.assert_not_called()
        self.handler(action='start', confirm=True, expected_recipients=10)
        self.control.assert_called_once_with('Promo', 'start', scheduled_at=None)

    def test_pause_needs_no_confirm(self):
        self.handler(action='pause')
        self.control.assert_called_once_with('Promo', 'pause', scheduled_at=None)


class ReadOnlyCallTests(unittest.TestCase):
    def test_a_user_without_a_relay_writer_role_calls_and_lists_read_tools_only(self):
        send = Mock()
        with patch('relay_core.permissions.can_write', return_value=False), patch('relay_core.messaging.send', send), \
                patch('relay_core.api.messages', return_value={'items': [], 'has_more': False, 'first': None, 'last': None,
                                                               'total': 0}) as messages:
            denied = registry.call('chat_send_text', {'message': MSG, 'text': 'Hi', 'request_key': KEY})
            allowed = registry.call('messages_list', {'contact': CON, 'limit': 3})
            tools = registry.callable_tools()
        send.assert_not_called()
        self.assertTrue(denied['isError'])
        self.assertEqual(denied['content'][0]['text'], 'Not permitted: Your Relay role can only read')
        self.assertFalse(allowed['isError'])
        messages.assert_called_once()
        self.assertTrue(tools and all(entry.safety == READ for entry in tools))
        self.assertGreater(len(registry.listed()), len(tools))



class TemplateHeaderSourceTests(unittest.TestCase):
    """templates_media_upload reads a chat message's attachment or a File itself, so the agent never passes bytes."""
    RAW = b'\xff\xd8\xff\xe0 picture'

    def upload(self, **arguments):
        from frappe.exceptions import PermissionError as FrappePermissionError
        from werkzeug.wrappers import Response
        picture = Response(self.RAW, content_type='image/jpeg', headers={'Content-Disposition': 'attachment; filename="photo.jfif"'})
        file = Mock(file_name='logo.png', get_content=Mock(return_value=self.RAW))
        read = Mock(side_effect=FrappePermissionError('Not permitted')) if arguments.pop('denied', False) else Mock(return_value=picture)
        with patch('relay_core.attachments.read', read), patch('relay_core.file_limits.get_media_max_bytes', return_value=5_000_000), \
                patch('frappe.core.doctype.file.utils.find_file_by_url', return_value=arguments.pop('file', file)), \
                patch('relay_core.template_media.upload', return_value={'id': '9'}) as upload, \
                patch('relay_core.whatsapp.execute', return_value={'handle': '4::h'}) as execute, patch.object(coordination, 'audit'):
            result = registry.call('templates_media_upload', {'channel': CH, 'media_type': 'image', **arguments})
        return result, read, file, upload, execute

    def test_it_uploads_the_attachment_of_a_chat_message(self):
        import base64
        result, read, _, upload, execute = self.upload(message=MSG)
        self.assertEqual(result['structuredContent'], {'id': '9', 'handle': '4::h'})
        read.assert_called_once_with(MSG, download=1)
        data = base64.b64encode(self.RAW).decode()
        self.assertEqual(upload.call_args.args, (CH, 'image', 'photo.jfif', data))
        self.assertEqual((execute.call_args.args[1]['mime_type'], execute.call_args.args[1]['content_base64']), ('image/jpeg', data))

    def test_it_uploads_a_file_as_raw_bytes(self):
        import base64
        result, _, file, upload, _ = self.upload(file_url='/private/files/logo.png')
        self.assertFalse(result['isError'], result)
        file.get_content.assert_called_once_with(encodings=())
        self.assertEqual(upload.call_args.args, (CH, 'image', 'logo.png', base64.b64encode(self.RAW).decode()))

    def test_a_message_or_file_the_user_cannot_read_is_refused(self):
        for arguments in ({'message': MSG, 'denied': True}, {'file_url': '/private/files/other.png', 'file': None}):
            result, _, _, upload, execute = self.upload(**arguments)
            self.assertTrue(result['isError'], arguments)
            self.assertIn('Not permitted', result['content'][0]['text'])
            upload.assert_not_called()
            execute.assert_not_called()

    def test_it_needs_exactly_one_source(self):
        for arguments in ({}, {'message': MSG, 'file_url': '/files/a.png'},
                          {'message': MSG, 'filename': 'a.png', 'content_base64': 'AA=='}):
            result, read, _, upload, _ = self.upload(**arguments)
            self.assertEqual(result['content'][0]['text'], 'Give exactly one of message, file_url or content_base64', arguments)
            read.assert_not_called()
            upload.assert_not_called()
        result, *_ = self.upload(content_base64='AA==')
        self.assertEqual(result['content'][0]['text'], 'Give a filename with content_base64')
        self.assertIn('invalid format', check(registry.TOOLS['templates_media_upload'].schema,
                                       {'channel': CH, 'media_type': 'image', 'file_url': 'https://x.test/a.png'}))


class TemplateManagerCallTests(unittest.TestCase):
    """A Relay Template Manager without a Relay writer role calls the template tools and no other change tool."""

    def call(self, name, arguments, template_manager=True):
        with patch('relay_core.permissions.can_write', return_value=False), \
                patch('relay_core.permissions.is_template_manager', return_value=template_manager), \
                patch.object(coordination, 'audit'), patch('relay_core.ai_features.is_enabled', return_value=True), \
                patch('relay_core.whatsapp.execute', return_value={'id': '1'}) as execute, \
                patch('relay_core.bulk_campaigns.create_with_rows', return_value={}) as campaign, \
                patch('relay_core.ai.configuration.save', return_value={}) as skill, \
                patch('relay_core.messaging.send', return_value={}) as send:
            return registry.call(name, arguments), execute, campaign, skill, send

    def test_it_creates_updates_and_deletes_templates(self):
        for name, operation in (('templates_create', 'templates.create'), ('templates_update', 'templates.update'),
                                ('templates_delete', 'templates.delete')):
            result, execute, *_ = self.call(name, CASES[name][0])
            self.assertFalse(result['isError'], (name, result))
            self.assertEqual(execute.call_args.args[0], operation)

    def test_it_is_refused_other_change_tools(self):
        for name in ('skills_save', 'campaigns_create', 'chat_send_text'):
            result, *targets = self.call(name, CASES[name][0])
            self.assertEqual(result['content'][0]['text'], 'Not permitted: Your Relay role can only read', name)
            for target in targets:
                target.assert_not_called()

    def test_a_reader_without_the_role_cannot_create_a_template(self):
        result, execute, *_ = self.call('templates_create', CASES['templates_create'][0], template_manager=False)
        self.assertTrue(result['isError'])
        execute.assert_not_called()

    def test_it_lists_read_tools_and_the_template_tools_only(self):
        with patch('relay_core.permissions.can_write', return_value=False), \
                patch('relay_core.permissions.is_template_manager', return_value=True):
            changes = {entry.name for entry in registry.callable_tools() if entry.safety != READ}
        self.assertEqual(changes, registry.TEMPLATE_TOOLS)


class AISetupTests(unittest.TestCase):
    def handler(self, tool, **arguments):
        with patch('relay_core.ai_features.is_enabled', return_value=True):
            return registry.TOOLS[tool].handler(**arguments)

    def test_ai_switch_off_refuses_skills_with_the_system_manager_hint(self):
        from relay_core.mcp_tools.ai import AI_OFF
        save = Mock()
        with patch('relay_core.ai_features.is_enabled', return_value=False), patch('relay_core.ai.configuration.save', save), \
                patch.object(coordination, 'run', side_effect=lambda entry, arguments: entry.handler(**arguments)):
            for name, arguments in (('skills_list', {}), ('skills_save', CASES['skills_save'][0])):
                result = registry.call(name, arguments)
                self.assertTrue(result['isError'])
                self.assertEqual(result['content'][0]['text'], AI_OFF)
        save.assert_not_called()

    def test_events_and_knowledge_work_while_ai_is_off(self):
        with patch('relay_core.ai_features.is_enabled', return_value=False), \
                patch.object(coordination, 'run', side_effect=lambda entry, arguments: entry.handler(**arguments)):
            for name in ('events_list', 'events_save', 'knowledge_list', 'knowledge_save', 'persona_save'):
                arguments, targets, _ = CASES[name]
                with patch.object(importlib.import_module(targets[0][0]), targets[0][1], Mock(return_value=targets[0][2])) as core:
                    result = registry.call(name, arguments)
                self.assertFalse(result['isError'], (name, result))
                core.assert_called_once()

    def test_persona_reads_with_the_user_permissions_and_needs_a_key_to_create(self):
        import frappe
        with patch('relay_core.ai.persona.find', return_value=None) as find, \
                patch('relay_core.mcp_tools.ai.require_access') as access:
            self.assertEqual(registry.TOOLS['persona_read'].handler(company='Example Co'), {'persona': None})
            registry.TOOLS['persona_read'].handler(company='Example Co', audience='Customer')
        access.assert_called_with('Relay AI Persona')
        self.assertEqual(find.call_args_list[0].args, ('Example Co', frappe.get_list, None))
        self.assertEqual(find.call_args.args, ('Example Co', frappe.get_list, 'Customer'))
        with patch('relay_core.ai.persona.save', return_value={'name': 'RELAY-PER-0000000001'}) as save:
            with self.assertRaisesRegex(registry.ToolError, 'request_key is required'):
                registry.TOOLS['persona_save'].handler(values={'persona_name': 'Mira'})
            registry.TOOLS['persona_save'].handler(values={'enabled': 0}, name='RELAY-PER-0000000001')
        save.assert_called_once_with({'enabled': 0}, 'RELAY-PER-0000000001')
        self.assertTrue(registry.TOOLS['persona_save'].once)

    def test_event_status_says_ai_off_instead_of_failing(self):
        from relay_core.mcp_tools.ai import MEMORY_OFF
        with patch('relay_core.ai_features.is_enabled', return_value=False), \
                patch('relay_core.mcp_tools.ai.record', return_value={'name': 'Fair-001'}) as record:
            status = registry.TOOLS['events_status'].handler(name='Fair-001')
        self.assertEqual(status, {'name': 'Fair-001', 'memory_status': 'AI off', 'note': MEMORY_OFF})
        record.assert_called_once_with('Relay AI Event', 'Fair-001', ())

    def test_creating_needs_a_request_key_but_changing_does_not(self):
        save = Mock(return_value={'name': 'Orders-001'})
        with patch('relay_core.ai.configuration.save', save), \
                patch('relay_core.mcp_tools.ai.permitted_document', return_value=Mock(enabled=0, mode='Shadow')):
            with self.assertRaisesRegex(registry.ToolError, 'request_key is required'):
                self.handler('skills_save', values=SKILL)
            self.handler('skills_save', values={'title': 'Orders'}, name='Orders-001')
        save.assert_called_once_with({'title': 'Orders'}, 'Orders-001')

    def test_live_skill_needs_confirm(self):
        from relay_core.mcp_tools.ai import LIVE
        save = Mock(return_value={'name': 'Orders-001'})
        live = Mock(enabled=1, mode='Automatic')
        with patch('relay_core.ai.configuration.save', save), patch('relay_core.mcp_tools.ai.permitted_document', return_value=live):
            with self.assertRaisesRegex(registry.ToolError, LIVE):
                self.handler('skills_save', values=dict(SKILL, enabled=1, mode='Automatic'), request_key=KEY)
            with self.assertRaisesRegex(registry.ToolError, LIVE):  # An edit of a skill that is already live.
                self.handler('skills_save', values={'title': 'Orders'}, name='Orders-001')
            save.assert_not_called()
            self.handler('skills_save', values={'enabled': 0}, name='Orders-001')
            self.handler('skills_save', values={'title': 'Orders'}, name='Orders-001', confirm=True)
        self.assertEqual(save.call_count, 2)

    def test_missing_required_fields_are_named(self):
        import frappe
        error = frappe.MandatoryError('[Relay AI Event, Fair-001]: description, audience')
        self.assertEqual(registry.failure(error)['content'][0]['text'], 'Fill in the required fields: description, audience')

    def test_skill_lists_are_json_text_in_core_and_arrays_over_mcp(self):
        result, _ = run_case('skills_list', *CASES['skills_list'][:2])
        self.assertEqual(result['items'][0]['allowed_tools'], [{'capability': 'orders'}])
        self.assertEqual(result['items'][0]['allowed_actions'], [])

    def test_validation_problems_and_attach_shape_are_checked(self):
        self.assertIn('must be one of', check(registry.TOOLS['skills_save'].schema, {'values': {'mode': 'Live'}}))
        self.assertIn('audience is required', check(registry.TOOLS['events_save'].schema, {'values': {'title': 'x'}}))
        self.assertIn('request_key is required', check(registry.TOOLS['events_attach'].schema, {'name': 'Fair-001', 'url': 'https://x.test'}))
        self.assertTrue(registry.TOOLS['events_attach'].large)
        self.assertTrue(registry.TOOLS['events_attach'].annotations['idempotentHint'])


if __name__ == '__main__':
    unittest.main()


def media(raw=b'\xff\xd8picture', mime='image/jpeg', filename='photo.jpg'):
    return Mock(get_data=Mock(return_value=raw), mimetype=mime,
                headers={'Content-Disposition': f'attachment; filename="{filename}"'})


class MediaReadTests(unittest.TestCase):
    def call(self, response, **arguments):
        with patch('relay_core.attachments.read', return_value=response) as read:
            answer = registry.call('messages_media_read', {'message': MSG, **arguments})
        read.assert_called_once_with(MSG, download=1)
        return answer

    def test_a_picture_comes_back_as_an_image_block_without_base64_text(self):
        answer = self.call(media())
        self.assertFalse(answer['isError'])
        self.assertEqual(answer['content'], [{'type': 'image', 'data': '/9hwaWN0dXJl', 'mimeType': 'image/jpeg'}])
        self.assertEqual(answer['structuredContent'], {'filename': 'photo.jpg', 'content_type': 'image/jpeg', 'size': 9})

    def test_base64_returns_any_media_with_its_type(self):
        answer = self.call(media(b'OggS', 'audio/ogg', 'voice.ogg'), format='base64')
        self.assertEqual(answer['structuredContent'], {'filename': 'voice.ogg', 'content_type': 'audio/ogg', 'size': 4,
                                                       'content_base64': 'T2dnUw=='})
        self.assertNotIn('T2dnUw==', answer['content'][0]['text'])  # The bytes go once, in the structured content.

    def test_a_full_size_clip_answers_in_about_four_thirds_of_its_bytes(self):
        import json
        answer = self.call(media(b'x' * 3_750_000, 'audio/ogg', 'voice.ogg'), format='base64')
        self.assertLess(len(json.dumps(answer)), 5_100_000)

    def test_a_voice_note_is_not_a_picture_and_large_media_is_refused(self):
        self.assertEqual(self.call(media(b'OggS', 'audio/ogg'))['content'][0]['text'], 'This media is not a picture')
        large = self.call(media(b'x' * 3_750_001), format='base64')
        self.assertEqual(large['content'][0]['text'], 'The media is larger than 3.75 MB')

    def test_it_is_a_read_tool_that_a_reader_may_call(self):
        with patch('relay_core.permissions.can_write', return_value=False):
            self.assertFalse(self.call(media())['isError'])
        self.assertEqual(registry.TOOLS['messages_media_read'].safety, READ)


class DocumentReadTests(unittest.TestCase):
    def call(self, response=None, message_data=None, **arguments):
        source = Mock(message_data=message_data or {'kind': 'document', 'media': {'id': 'm1'}})
        with patch('relay_core.messaging.readable_message', return_value=(source, Mock())) as readable, \
                patch('relay_core.attachments.read', return_value=response) as read:
            answer = registry.call('messages_document_read', {'message': MSG, **arguments})
        readable.assert_called_once_with(MSG)
        return answer, read

    def test_a_text_document_comes_back_cut_to_max_characters(self):
        answer, read = self.call(media(b'Order 42\n\nTwo shirts', 'application/octet-stream', 'order.txt'), max_characters=8)
        read.assert_called_once_with(MSG, download=1)
        self.assertEqual(answer['structuredContent'], {'message': MSG, 'kind': 'document', 'filename': 'order.txt',
                                                       'content_type': 'application/octet-stream', 'size': 20,
                                                       'text': 'Order 42', 'truncated': True})

    def test_a_spreadsheet_is_read_by_its_extension(self):
        import io

        from openpyxl import Workbook
        book, raw = Workbook(), io.BytesIO()
        book.active.append(['Shirt', 450])
        book.save(raw)
        answer, _ = self.call(media(raw.getvalue(), 'application/octet-stream', 'rates.xlsx'))
        self.assertEqual(answer['structuredContent']['text'], '# Sheet\nShirt | 450')

    def test_location_and_contact_cards_return_their_fields_without_a_download(self):
        place = {'latitude': 9.92, 'longitude': 78.12, 'name': 'Shop'}
        answer, read = self.call(message_data={'kind': 'location', 'location': place})
        self.assertEqual(answer['structuredContent'], {'message': MSG, 'kind': 'location', 'location': place})
        read.assert_not_called()
        cards = [{'name': {'formatted_name': 'Ravi'}, 'phones': [{'phone': '+91 90000 00002'}]}]
        answer, _ = self.call(message_data=json.dumps({'kind': 'contacts', 'contacts': cards}))
        self.assertEqual(answer['structuredContent']['contacts'], cards)

    def test_pictures_unknown_types_and_large_files_are_refused(self):
        for response, error in ((media(), 'This is a picture; use messages_media_read'),
                                (media(b'MZ', 'application/octet-stream', 'tool.exe'), 'This file type is not read'),
                                (media(b'x' * (10 * 1024 * 1024 + 1), 'application/pdf', 'big.pdf'),
                                 'The document is larger than 10 MB')):
            with self.subTest(error=error):
                answer, _ = self.call(response)
                self.assertTrue(answer['isError'])
                self.assertEqual(answer['content'][0]['text'], error)

    def test_it_is_a_read_tool_that_a_reader_may_call(self):
        with patch('relay_core.permissions.can_write', return_value=False):
            self.assertFalse(self.call(media(b'hi', 'text/plain', 'a.txt'))[0]['isError'])
        self.assertEqual(registry.TOOLS['messages_document_read'].safety, READ)


class TemplateUpdateNameTests(unittest.TestCase):
    def test_update_takes_the_name_of_the_synced_template(self):
        from unittest import mock

        import frappe

        from relay_core.mcp_tools import templates
        with mock.patch.object(frappe, 'db', Mock(get_value=Mock(return_value='order_ready'))) as db, \
                mock.patch('relay_core.whatsapp.execute', return_value={}) as execute:
            templates.templates_update(CH, '12', [{'type': 'BODY', 'text': 'x'}])
        self.assertEqual(db.get_value.call_args.args[1]['template_id'], '12')
        self.assertEqual(execute.call_args.args[1]['name'], 'order_ready')

    def test_update_refuses_an_unknown_id(self):
        from unittest import mock

        import frappe

        from relay_core.mcp_tools import templates
        from relay_core.mcp_tools.registry import ToolError
        with mock.patch.object(frappe, 'db', Mock(get_value=Mock(return_value=None))), \
                mock.patch('relay_core.whatsapp.execute') as execute, self.assertRaises(ToolError):
            templates.templates_update(CH, '99', [{'type': 'BODY', 'text': 'x'}])
        execute.assert_not_called()
