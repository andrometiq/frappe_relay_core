"""Ticket dashboard numbers equal the ticket list and inbox rows their links open, and first response, waiting and access
rules hold on real queries.

Run from the app folder: SITES_PATH=../../sites ../../env/bin/python -B tests/integration_ticket_dashboard_site.py
Runs on RELAY_TEST_SITE (default relay.test) inside one transaction that is always rolled back. Needs the Customer
business type, a WhatsApp channel and ticket statuses of type Open and Closed."""
import json
import os
import sys
import time

import frappe

SITE = os.environ.get('RELAY_TEST_SITE', 'relay.test')
SITES = os.environ['SITES_PATH']


class Fixtures:
    """Hook-free inserts with chosen times, so no document event can commit; the caller rolls back."""

    def __init__(self):
        self.tag = 'zz-dashboard-' + frappe.generate_hash(length=6)
        self.count = 0

    def insert(self, doctype, at=None, owner='Administrator', **values):
        self.count += 1
        stamp = at or frappe.utils.now_datetime()
        values = {'name': f'{self.tag}-{self.count}', **values, 'creation': stamp, 'modified': stamp,
                  'owner': owner, 'modified_by': owner, 'docstatus': 0}
        columns = ','.join(f'`{column}`' for column in values)
        frappe.db.sql(f"insert into `tab{doctype}` ({columns}) values ({','.join(['%s'] * len(values))})", list(values.values()))
        return values['name']

    def user(self, key, roles):
        name = f'{self.tag}-{key}@example.invalid'
        self.insert('User', name=name, email=name, first_name=key, enabled=1, user_type='System User')
        for index, role in enumerate(roles, 1):
            self.insert('Has Role', parent=name, parenttype='User', parentfield='roles', role=role, idx=index)
        return name


def ago(**delta):
    return frappe.utils.add_to_date(frappe.utils.now_datetime(), **{key: -value for key, value in delta.items()})


class Scenario:
    def __init__(self, fixtures):
        self.f = fixtures
        tag = fixtures.tag
        self.open = frappe.get_all('Relay Ticket Status', filters={'state': 'Open'}, pluck='name', limit_page_length=1)[0]
        self.closed = frappe.get_all('Relay Ticket Status', filters={'state': 'Closed'}, pluck='name', limit_page_length=1)[0]
        self.channel = frappe.get_all('Relay Channel', filters={'channel': 'WhatsApp'}, pluck='name', limit_page_length=1)[0]
        frappe.db.set_value('Relay Contact Type', 'Customer', {'enabled': 1, 'grouping_field': 'customer_group'}, update_modified=False)
        frappe.db.delete('Relay Business Group Field', {'parent': 'Customer', 'parenttype': 'Relay Contact Type'})
        self.agent = fixtures.user('agent', ['Relay Communication Manager'])
        self.other = fixtures.user('other', ['Relay Communication Manager'])
        self.outsider = fixtures.user('outsider', ['Relay Communication User'])
        self.group = tag + '-group'
        self.grouped = fixtures.insert('Customer', customer_name=tag + '-grouped', customer_group=self.group)
        self.ungrouped = fixtures.insert('Customer', customer_name=tag + '-ungrouped', customer_group=None)
        self.person = fixtures.insert('Relay Contact', contact=None, display_name=tag + '-person')
        self.stranger = fixtures.insert('Relay Contact', contact=None, display_name=tag + '-stranger')

    def message(self, at, direction, sender=None, contact=None, record=None):
        name = self.f.insert('Relay Message', at=at, relay_contact=contact or self.person, channel=self.channel, direction=direction,
                             content=self.f.tag, sent_at=at, business_doctype=record and 'Customer', business_name=record,
                             source_key=sender and self.f.tag + '-key-' + str(self.f.count + 1))
        if sender:
            key = frappe.db.get_value('Relay Message', name, 'source_key')
            self.f.insert('Relay Message Action', at=at, owner=sender, request_key=key, operation='send', payload='{}',
                          payload_hash=key, status='Sent', outbound_message=name)
        return name

    def ticket(self, at, status, assigned_to=None, record=None, first_message=None, modified=None):
        name = self.f.insert('Relay Ticket', at=at, subject=self.f.tag, ticket_status=status, assigned_to=assigned_to,
                             business_doctype=record and 'Customer', business_name=record, ai_disabled=1)
        frappe.db.set_value('Relay Ticket', name, 'modified', modified or frappe.utils.now_datetime(), update_modified=False)
        if first_message:
            self.f.insert('Relay Ticket Message', parent=name, parenttype='Relay Ticket', parentfield='messages', idx=1, message=first_message)
        return name

    def version(self, ticket, at, *changes):
        self.f.insert('Version', at=at, ref_doctype='Relay Ticket', docname=ticket, data=json.dumps({'changed': list(changes)}))

    def chat(self, doctype, record, last_message, unread=0):
        at = frappe.db.get_value('Relay Message', last_message, 'sent_at')
        frappe.db.delete('Relay Chat', {'business_doctype': doctype, 'business_name': record})
        self.f.insert('Relay Chat', business_doctype=doctype, business_name=record, title=self.f.tag, last_message=last_message,
                      last_message_at=at, last_contact=self.person, last_channel=self.channel, unread_count=unread, is_unread=int(unread > 0))

    def build(self):
        """The grouped customer's ticket was assigned to the agent two hours ago; the agent replied before the assignment
        and an hour after it, and another user replied in between. The first response is the hour."""
        self.message(ago(hours=3), 'Outgoing', self.agent, record=self.grouped)
        self.message(ago(minutes=90), 'Outgoing', self.other, record=self.grouped)
        replied = self.message(ago(hours=1), 'Outgoing', self.agent, record=self.grouped)
        self.assigned = self.ticket(ago(days=3), self.open, self.agent, self.grouped)
        self.version(self.assigned, ago(hours=2), ['assigned_to', None, self.agent])
        self.waiting_reply = self.ticket(ago(hours=1), self.open, self.other, self.ungrouped)
        self.chat('Customer', self.grouped, replied)
        self.chat('Customer', self.ungrouped, self.message(ago(minutes=30), 'Incoming', record=self.ungrouped), unread=1)
        first = self.message(ago(hours=5), 'Incoming')
        self.unlinked = self.ticket(ago(hours=5), self.open, first_message=first)
        self.chat('Relay Contact', self.person, self.message(ago(minutes=10), 'Outgoing', self.agent))
        self.chat('Relay Contact', self.stranger, self.message(ago(minutes=5), 'Outgoing', self.agent, contact=self.stranger))
        self.resolved = self.ticket(ago(hours=4), self.closed, self.agent, self.grouped)
        self.version(self.resolved, ago(hours=2), ['ticket_status', self.open, self.closed])


def directory_total(**filters):
    from relay_core import tickets
    return tickets.directory(with_total=1, limit=1, **filters)['total']


def inbox_total(**filters):
    from relay_core import queue_counts
    frappe.cache.set_value(queue_counts.GENERATION_KEY, frappe.generate_hash(length=10))
    return queue_counts.read(rows='business', **filters)['all']


def check_ticket_links(result):
    """Each ticket number equals the directory total of the filters its link opens."""
    window = {'created_after': result['range']['start'], 'created_before': result['range']['end']}
    resolved = {'resolved_after': result['range']['start'], 'resolved_before': result['range']['end']}
    assert result['totals']['created'] == directory_total(**window), 'Created'
    assert result['totals']['resolved'] == directory_total(**resolved), 'Resolved'
    cutoff = result['range']['overdue_before']
    for person in result['people']:
        user = person['user']
        assert person['open'] == directory_total(state='Open', assigned_to=user), ('open', user)
        assert person['overdue'] == directory_total(state='Open', assigned_to=user, created_before=cutoff), ('overdue', user)
        assert person['resolved'] == directory_total(assigned_to=user, **resolved), ('resolved', user)
    for group in result['groups']:
        if not group['linked']:
            continue
        scope = {'business_type': group['business_doctype']} if group['business_doctype'] else {'unlinked': 1}
        assert group['open'] == directory_total(state='Open', **scope), ('group open', group['business_doctype'])
        assert group['created'] == directory_total(**scope, **window), ('group created', group['business_doctype'])
        for kind in group['types']:
            assert kind['open'] == directory_total(state='Open', ticket_type=kind['ticket_type'], **scope), ('type', kind)
        for row in group['rows']:
            values = dict(scope, group=row['value'])
            assert row['open'] == directory_total(state='Open', **values), ('row open', row['value'])
            assert row['created'] == directory_total(**values, **window), ('row created', row['value'])
            for kind in row['types']:
                assert kind['open'] == directory_total(state='Open', ticket_type=kind['ticket_type'], **values), ('row type', kind)
    print(f"PASS ticket links: people={len(result['people'])} groups={len(result['groups'])}")


def check_message_links(result):
    """Each message number equals the inbox count of the filters its link opens."""
    messages = result['messages']
    assert messages['totals']['needs_reply'] == inbox_total(reply='needed')
    assert messages['totals']['waiting'] == inbox_total(reply='waiting')
    for kind in messages['types']:
        scope = {'business_type': kind['business_doctype'] or 'none'}
        assert kind['needs_reply'] == inbox_total(reply='needed', **scope), ('needs reply', scope)
        assert kind['waiting'] == inbox_total(reply='waiting', **scope), ('waiting', scope)
        for row in kind['rows']:
            assert row['needs_reply'] == inbox_total(reply='needed', group=row['value'], **scope), ('group', row['value'])
            assert row['waiting'] == inbox_total(reply='waiting', group=row['value'], **scope), ('group waiting', row['value'])
    print(f"PASS message links: types={len(messages['types'])}")


def check_scenario(scenario, result):
    agent = next(row for row in result['people'] if row['user'] == scenario.agent)
    assert agent['first_response'] == {'answered': 1, 'waiting': 0, 'avg': 3600}, agent['first_response']
    assert agent['overdue'] >= 1 and agent['oldest_open']['name'] == scenario.assigned
    assert agent['resolved'] == 1 and abs(agent['resolution_avg'] - 7200) < 5
    other = next(row for row in result['people'] if row['user'] == scenario.other)
    assert other['first_response'] == {'answered': 0, 'waiting': 1, 'avg': None}, 'A reply by another user never counts'
    from relay_core.chat_conditions import needs_reply, waiting
    chats = {(row.business_doctype, row.business_name) for row in frappe.get_list(
        'Relay Chat', filters=[waiting()], fields=['business_doctype', 'business_name'], limit_page_length=0)}
    assert ('Customer', scenario.grouped) in chats, 'A record chat with an open ticket waits on the customer'
    assert ('Relay Contact', scenario.person) in chats, 'A contact chat with an open ticket waits on the customer'
    assert ('Relay Contact', scenario.stranger) not in chats, 'A chat without an open ticket does not wait'
    needing = {row.business_name for row in frappe.get_list('Relay Chat', filters=[needs_reply()], fields=['business_name'], limit_page_length=0)}
    assert scenario.ungrouped in needing and scenario.grouped not in needing
    customer = next(group for group in result['groups'] if group['business_doctype'] == 'Customer')
    assert customer['field'] == 'customer_group' and any(row['value'] == scenario.group for row in customer['rows'])
    print('PASS first response, waiting on customer and groups')


def check_outsider(scenario):
    """A user without access to the Customer type sees no Customer tickets, groups or chats."""
    from relay_core import ticket_dashboard
    frappe.set_user(scenario.outsider)
    result = ticket_dashboard.metrics('7d')
    assert not any(group['business_doctype'] == 'Customer' for group in result['groups'])
    assert not any(kind['business_doctype'] == 'Customer' for kind in result['messages']['types'])
    assert scenario.agent not in {row['user'] for row in result['people']}
    print('PASS an outsider sees no counts of other business types')


def main():
    frappe.init(site=SITE, sites_path=SITES)
    frappe.connect()

    def refuse_commit(*args, **kwargs):
        raise AssertionError('This test must not commit')
    frappe.db.commit = refuse_commit
    fixtures = Fixtures()
    try:
        frappe.set_user('Administrator')
        scenario = Scenario(fixtures)
        scenario.build()
        frappe.clear_cache(doctype='Relay Contact Type')
        from relay_core import ticket_dashboard
        started = time.monotonic()
        result = ticket_dashboard.metrics('30d')
        print(f'TIME metrics 30d: {(time.monotonic() - started) * 1000:.0f} ms')
        check_scenario(scenario, result)
        check_ticket_links(result)
        check_message_links(result)
        check_outsider(scenario)
    finally:
        frappe.set_user('Administrator')
        frappe.db.rollback()
        frappe.clear_cache(doctype='Relay Contact Type')
        assert not frappe.db.exists('User', {'name': ['like', fixtures.tag + '%']})
        print('CLEANUP rolled back; no fixture rows remain')
        frappe.destroy()


if __name__ == '__main__':
    sys.exit(main())
