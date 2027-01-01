"""Approved templates a campaign flow sends by itself: reminders and message steps, through the campaign's bulk call."""
import json

import frappe
from frappe import _dict
from redis.exceptions import LockError

from relay_core import bulk_sheet, whatsapp
from relay_core.flows.contracts import render
from relay_core.flows.waiting import template_key
from relay_core.hub_channels import hub_arguments

RECIPIENT = 'Relay Campaign Recipient'


def header_parameter(hub, campaign, snapshot, row, arguments):
    """The Hub header of the row's own file or link, as its campaign message had it."""
    from relay_core import bulk_campaigns
    from relay_core.campaign_media import checked_file
    item = (arguments.get('values') or {}).get('header_media')
    if not item or isinstance(item, str):
        return None  # A link is a plain value of the row.
    kind = next(field['media'] for field in snapshot['fields'] if field.get('media'))
    attachment = json.loads(campaign.column_map or '{}').get('header_attachment') or {}
    if attachment.get('mode') == 'static':
        fresh = bulk_campaigns.media_upload(hub, campaign)
        if fresh:
            campaign.update(fresh)
            frappe.db.set_value('Relay Campaign', campaign.name, fresh, update_modified=False)
        media_id = campaign.media_id
    else:
        file, mime = checked_file(item, kind, campaign.name)
        media_id = bulk_campaigns.row_media_id(hub, campaign, row, arguments, (file, mime, kind, item))
    return {'id': media_id, **({'filename': item['filename']} if kind == 'document' else {})}


def message(hub, campaign, snapshot, row, spec, values) -> dict:
    """One Hub template message. A value the step does not set comes from the same field of the campaign row."""
    template, arguments = snapshot['flow']['templates'][template_key(spec)], json.loads(row.arguments or '{}')
    own, filled = arguments.get('values') or {}, {}
    for field in template['fields']:
        given = (spec.get('values') or {}).get(field['key'])
        filled[field['key']] = own.get(field['key']) if given is None else render(given, values)
    header = (header_parameter(hub, campaign, snapshot, row, arguments)
              if any(field.get('media') for field in template['fields']) else None)
    return {'operation': 'templates.send', 'to': row.destination, 'name': spec['name'], 'language': spec['language'],
            'components': bulk_sheet.build_components(template['fields'], filled, header)}


def add_to_contacts(channel: str, people: dict[str, str]) -> None:
    """A chat for each number with its name from the sheet, as a sheet import makes it: the kept reminder is how a tap on its button finds the run."""
    from relay_core.bulk_campaigns import sheet_contact
    from relay_core.contact_lifecycle import endpoint_key
    known = set(frappe.get_all('Relay Contact Endpoint', filters={'endpoint_key': ['in', [endpoint_key(channel, number) for number in people]]},
                               pluck='endpoint', limit_page_length=0))
    for number in sorted(set(people) - known):
        try:
            sheet_contact(channel, number, people[number])
        except (LockError, frappe.ValidationError, frappe.QueryDeadlockError):
            frappe.db.rollback()  # The reminder still goes out; its plain answer finds the open run.


def deliver(items) -> dict[str, bool]:
    """Send [(run, values, spec, key)] in bulk calls of one campaign each: key -> whether Hub took it. A repeated key
    returns the message Hub already holds, so nothing goes out twice. HubError means nothing is known; try again."""
    hub, taken, campaigns, actor = whatsapp.client(), {}, {}, frappe.session.user
    for item in items:
        campaigns.setdefault(item[0].campaign, []).append(item)
    for name, group in campaigns.items():
        campaign = frappe.get_doc('Relay Campaign', name)
        try:
            frappe.set_user(campaign.execution_user or actor)  # As the campaign's own message: this user may read its files.
            taken.update(deliver_campaign(hub, campaign, group))
        finally:
            frappe.set_user(actor)
    return taken


def deliver_campaign(hub, campaign, group) -> dict[str, bool]:
    from relay_core import bulk_campaigns
    from relay_core.bulk_timeline import catch_up, record, reserve
    taken = {}
    snapshot = json.loads(campaign.arguments)
    rows = {row.name: row for row in frappe.get_all(RECIPIENT, filters={'name': ['in', [run.campaign_recipient for run, *_ in group]]},
            fields=['name', 'destination', 'arguments'], limit_page_length=0)}
    ready = []
    for run, values, spec, key in group:
        row = _dict(rows[run.campaign_recipient], request_key=key, spec=spec)
        try:
            row.message = message(hub, campaign, snapshot, row, spec, values)
        except (ValueError, OSError, KeyError, frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError):
            frappe.log_error(title='Flow template could not be prepared')
            taken[key] = False
            continue
        ready.append(row)
    if not ready:
        return taken
    add_to_contacts(campaign.channel, {row.destination: json.loads(row.arguments or '{}').get('person') or '' for row in ready})
    catch_up(campaign, [run.campaign_recipient for run, *_ in group])
    first = reserve(len(ready))
    result = hub.call_tool('whatsapp.bulk', hub_arguments(campaign.channel, {
        'messages': [{'key': row.request_key, 'message': row.message} for row in ready]}))
    states = {row.get('key'): row.get('state') for row in result.get('deliveries') or [] if isinstance(row, dict)}
    held = [row for row in ready if bulk_campaigns.ADMISSION.get(states.get(row.request_key), 'Uncertain') in ('Queued', 'Uncertain')]
    taken.update({row.request_key: row in held for row in ready})
    for key in {template_key(row.spec) for row in held}:
        sent = [row for row in held if template_key(row.spec) == key]
        shown = _dict(name=campaign.name, channel=campaign.channel, template_name=sent[0].spec['name'],
                      language=sent[0].spec['language'])
        record(shown, {'template': snapshot['flow']['templates'][key]['template']}, sent, first)
        first += len(sent)
    frappe.db.commit()
    return taken
