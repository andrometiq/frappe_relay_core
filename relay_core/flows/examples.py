"""Ready flows a manager can add and change. Adding one saves a draft: it stays off until it is published and enabled."""
import copy

import frappe

WAIT = 'Please select one of the given options.'
BALANCE = [
    {'id': 'answer', 'kind': 'template', 'variable': 'answer', 'error_text': WAIT,
     'choices': [{'label': 'Yes', 'next': 'confirmed'}, {'label': 'No', 'next': 'reason'}],
     'reminders': [{'after': 30, 'unit': 'minutes', 'template': {'name': 'balance_reminder', 'language': 'en', 'values': {}}},
                   {'after': 1, 'unit': 'hours', 'template': {'name': 'balance_reminder', 'language': 'en', 'values': {}}}],
     'timeout': {'after': 1, 'unit': 'hours', 'outcome': 'Accepted by silence'}},
    {'id': 'confirmed', 'kind': 'end', 'text': 'Thank you for confirming your balance.', 'outcome': 'Confirmed'},
    {'id': 'reason', 'kind': 'input', 'text': 'Please tell us why the balance is not correct.', 'variable': 'reason',
     'input_type': 'choice', 'button': 'Choose a reason', 'error_text': WAIT,
     'choices': ['Payment not shown', 'Bill not received', 'Return not credited', 'Amount is wrong', 'Other reason'],
     'reminders': [{'after': 30, 'unit': 'minutes', 'text': 'Please choose a reason, so that we can check your balance.'}],
     'timeout': {'after': 1, 'unit': 'hours', 'outcome': 'Not confirmed'}},
    {'id': 'thanks', 'kind': 'end', 'text': 'Thank you. Our accounts team will check this and contact you.',
     'outcome': 'Not confirmed'}]
EXAMPLES = {'balance_confirmation': {
    'title': 'Balance confirmation', 'nodes': BALANCE,
    'settings': {'colors': {'Confirmed': 'green', 'Not confirmed': 'orange'}},
    'summary': 'Sends a statement and asks Yes or No. No asks for the reason. Nobody answers: two reminders, then accepted by silence.'}}


def require() -> None:
    from relay_core import features
    from relay_core.permissions import require_access
    require_access(manage=True)
    features.require('flows')


@frappe.whitelist(methods=['GET'])
def directory():
    require()
    return [{'name': name, 'title': row['title'], 'summary': row['summary']} for name, row in EXAMPLES.items()]


@frappe.whitelist(methods=['GET'])
def read(name):
    """The steps and settings of an example, to start a new draft with."""
    require()
    if name not in EXAMPLES:
        frappe.throw('Choose one of the example flows')
    return {'name': name, 'execution_user': frappe.session.user, **copy.deepcopy(EXAMPLES[name])}


@frappe.whitelist(methods=['POST'])
def add(name, channel, execution_user, title=None):
    """Save an example as a draft flow, switched off."""
    from relay_core.flows.service import save
    example = read(name)
    return save({'title': title or example['title'], 'channel': channel, 'execution_user': execution_user,
                 'nodes': example['nodes'], 'settings': example['settings']})
