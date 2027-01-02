"""App-extensible business record side-panel hook dispatcher (`relay_record_panel`).

Custom apps register a dotted hook path in their `hooks.py`:
    relay_record_panel = "my_app.panel.get_record_panel"
or a list of dotted paths, or a dict mapping DocType (or "*") to dotted paths.

Each hook receives `(doctype, name)` only after `frappe.has_permission(doctype, "read", name)` passes,
exceptions are caught and logged safely, and outputs are normalized to:
    {
        "kpis": [{"label": str, "value": str, "tone": str}],
        "cards": [{"title": str, "items": [{"label": str, "value": str}]}],
        "actions": [{"id": str, "label": str, "method": str, "style": str, "confirm": str | bool}],
    }
"""
import re

import frappe

HOOK_NAME = 'relay_record_panel'
ALLOWED_TONES = frozenset({'neutral', 'positive', 'warning', 'danger', 'info'})
ALLOWED_STYLES = frozenset({'default', 'primary', 'secondary', 'danger', 'subtle'})
METHOD_PATTERN = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$')

MAX_KPIS = 12
MAX_CARDS = 12
MAX_CARD_ITEMS = 25
MAX_ACTIONS = 12


def empty_panel() -> dict:
    return {'kpis': [], 'cards': [], 'actions': []}


def _text(value, limit: int) -> str:
    if value is None:
        return ''
    return ' '.join(str(value).split())[:limit]


def _hook_paths(doctype: str) -> list[str]:
    """Collect dotted hook paths registered under `relay_record_panel` for `doctype`."""
    hooks = frappe.get_hooks(HOOK_NAME) or []
    paths = []
    if isinstance(hooks, str):
        paths = [hooks]
    elif isinstance(hooks, (list, tuple)):
        for item in hooks:
            if isinstance(item, str):
                paths.append(item)
            elif isinstance(item, dict):
                paths.extend(_dict_paths(item, doctype))
    elif isinstance(hooks, dict):
        paths.extend(_dict_paths(hooks, doctype))
    return [path.strip() for path in dict.fromkeys(paths) if isinstance(path, str) and path.strip()]


def _dict_paths(mapping: dict, doctype: str) -> list[str]:
    found = []
    for key in ('*', doctype):
        entry = mapping.get(key)
        if isinstance(entry, str):
            found.append(entry)
        elif isinstance(entry, (list, tuple)):
            found.extend(item for item in entry if isinstance(item, str))
    return found


def _normalize_kpi(item) -> dict | None:
    if not isinstance(item, dict):
        return None
    label = _text(item.get('label'), 140)
    if not label:
        return None
    tone = str(item.get('tone') or 'neutral').strip().lower()
    if tone not in ALLOWED_TONES:
        tone = 'neutral'
    return {'label': label, 'value': _text(item.get('value'), 200), 'tone': tone}


def _normalize_card(item) -> dict | None:
    if not isinstance(item, dict):
        return None
    title = _text(item.get('title'), 140)
    if not title:
        return None
    raw_items = item.get('items')
    if not isinstance(raw_items, list):
        raw_items = []
    items = []
    for entry in raw_items:
        if len(items) >= MAX_CARD_ITEMS:
            break
        if not isinstance(entry, dict):
            continue
        label = _text(entry.get('label'), 140)
        if not label:
            continue
        items.append({'label': label, 'value': _text(entry.get('value'), 500)})
    return {'title': title, 'items': items}


def _normalize_action(item) -> dict | None:
    if not isinstance(item, dict):
        return None
    action_id = _text(item.get('id'), 140)
    label = _text(item.get('label'), 140)
    method = str(item.get('method') or '').strip()
    if not action_id or not label or not method or len(method) > 200 or not METHOD_PATTERN.match(method):
        return None
    style = str(item.get('style') or 'default').strip().lower()
    if style not in ALLOWED_STYLES:
        style = 'default'
    raw_confirm = item.get('confirm')
    if isinstance(raw_confirm, str):
        confirm = _text(raw_confirm, 300)
    elif isinstance(raw_confirm, bool):
        confirm = raw_confirm
    else:
        confirm = False
    return {'id': action_id, 'label': label, 'method': method, 'style': style, 'confirm': confirm}


def normalize_panel(payload) -> dict:
    """Normalize a single hook payload into `{kpis, cards, actions}`."""
    result = empty_panel()
    if not isinstance(payload, dict):
        return result
    for raw in payload.get('kpis') or []:
        if len(result['kpis']) >= MAX_KPIS:
            break
        kpi = _normalize_kpi(raw)
        if kpi is not None:
            result['kpis'].append(kpi)
    for raw in payload.get('cards') or []:
        if len(result['cards']) >= MAX_CARDS:
            break
        card = _normalize_card(raw)
        if card is not None:
            result['cards'].append(card)
    for raw in payload.get('actions') or []:
        if len(result['actions']) >= MAX_ACTIONS:
            break
        action = _normalize_action(raw)
        if action is not None:
            result['actions'].append(action)
    return result


def get_record_panel(doctype: str, name: str) -> dict:
    """Dispatch registered `relay_record_panel` hooks for `(doctype, name)` after checking Desk read permission.

    Hook errors are logged and skipped so a faulty extension never breaks the inbox."""
    panel = empty_panel()
    if not doctype or not name:
        return panel
    if not frappe.has_permission(doctype, 'read', name):
        return panel
    seen_actions = set()
    for path in _hook_paths(doctype):
        try:
            hook = frappe.get_attr(path)
            raw = hook(doctype, name)
        except Exception as exc:
            frappe.log_error(title='Relay record panel hook failed',
                             message=f'{path} failed for {doctype} {name}: {exc}')
            continue
        normalized = normalize_panel(raw)
        for kpi in normalized['kpis']:
            if len(panel['kpis']) < MAX_KPIS:
                panel['kpis'].append(kpi)
        for card in normalized['cards']:
            if len(panel['cards']) < MAX_CARDS:
                panel['cards'].append(card)
        for action in normalized['actions']:
            if action['id'] not in seen_actions and len(panel['actions']) < MAX_ACTIONS:
                seen_actions.add(action['id'])
                panel['actions'].append(action)
    return panel
