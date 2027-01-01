"""The public MCP contract: no tool, argument, type or safety class disappears, nothing optional becomes required, and every
schema works in clients with strict schema rules. Additions are free; record them with `python tests/test_mcp_contract.py`."""
import inspect
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_core.mcp_tools  # noqa: E402,F401  Registers every tool.
from relay_core.mcp_tools import registry  # noqa: E402

CONTRACT = Path(__file__).with_name('mcp_contract.json')
KEYWORDS = {'type', 'properties', 'required', 'additionalProperties', 'items', 'anyOf', 'enum', 'const', 'default', 'description', 'pattern',
            'minimum', 'maximum', 'minLength', 'maxLength', 'minItems', 'maxItems'}


def shape(schema) -> dict:
    return {'types': sorted(types(schema)), 'enum': schema.get('enum'),
            **({'fields': {key: shape(item) for key, item in schema['properties'].items()},
                'required': sorted(schema.get('required', ()))} if 'properties' in schema else {})}


def types(schema) -> set:
    kind = schema.get('type')
    return {*(kind if isinstance(kind, list) else [kind] if kind else []), *(name for option in schema.get('anyOf', ()) for name in types(option))}


def contract() -> dict:
    """Listed tools with their arguments, and the older names, which only have to resolve."""
    return {'tools': {entry.name: {'safety': entry.safety, **shape(entry.schema)} for entry in sorted(registry.listed(), key=lambda entry: entry.name)},
            'legacy': sorted(entry.name for entry in registry.TOOLS.values() if not entry.listed)}


def breaks(old, new, path) -> list[str]:
    """What a client written for `old` loses with `new`."""
    if new is None:
        return [f'{path} disappeared']
    found = []
    if set(old['types']) - set(new['types']):
        found.append(f'{path} no longer takes {old["types"]}')
    if new.get('enum') and set(map(str, old.get('enum') or [None])) - set(map(str, new['enum'])):
        found.append(f'{path} lost an allowed value')
    if set(new.get('required', ())) - set(old.get('required', ())):
        found.append(f'{path} has a new required field')
    for name, field in old.get('fields', {}).items():
        found += breaks(field, new.get('fields', {}).get(name), f'{path}.{name}')
    return found


def levels(schema, path):
    yield path, schema
    for name, item in schema.get('properties', {}).items():
        yield from levels(item, f'{path}.{name}')
    if 'items' in schema:
        yield from levels(schema['items'], path + '[]')
    for option in schema.get('anyOf', ()):
        yield from levels(option, path + '|')


class ContractTests(unittest.TestCase):
    def test_nothing_a_client_relies_on_disappears(self):
        old, new = json.loads(CONTRACT.read_text()), contract()
        problems = [text for name, tool in old['tools'].items() for text in breaks(tool, new['tools'].get(name), name)]
        problems += [f'{name} changed its safety class' for name, tool in old['tools'].items()
                     if name in new['tools'] and new['tools'][name]['safety'] != tool['safety']]
        problems += [f'{name} disappeared' for name in old['legacy'] if name not in registry.TOOLS]
        self.assertEqual(problems, [])

    def test_every_tool_is_in_the_recorded_contract(self):
        self.assertEqual(set(contract()['tools']) - set(json.loads(CONTRACT.read_text())['tools']), set(),
                         'Run python tests/test_mcp_contract.py to record new tools')

    def test_the_check_sees_a_lost_field_a_new_required_field_and_a_lost_value(self):
        old = {'types': ['object'], 'enum': None, 'required': [], 'fields': {'mode': {'types': ['string'], 'enum': ['a', 'b']}}}
        self.assertEqual(breaks(old, {**old, 'fields': {}}, 't'), ['t.mode disappeared'])
        self.assertEqual(breaks(old, {**old, 'required': ['mode']}, 't'), ['t has a new required field'])
        self.assertEqual(breaks(old, {**old, 'fields': {'mode': {'types': ['string'], 'enum': ['a']}}}, 't'), ['t.mode lost an allowed value'])
        self.assertEqual(breaks(old, None, 't'), ['t disappeared'])


class PortableSchemaTests(unittest.TestCase):
    def test_every_handler_takes_every_argument_its_schema_offers(self):
        refused = []
        for entry in registry.listed():
            taken = inspect.signature(entry.handler).parameters
            offered = set(entry.schema['properties']) - ({'after_message'} if entry.chat else set())  # The coordination layer reads it.
            if not any(item.kind is item.VAR_KEYWORD for item in taken.values()):
                refused += [f'{entry.name}.{name}' for name in sorted(offered - set(taken))]
        self.assertEqual(refused, [])

    def test_every_schema_level_keeps_to_what_strict_clients_take(self):
        for entry in registry.listed():
            self.assertRegex(entry.name, r'^[a-z][a-z0-9_]{1,63}$')
            self.assertLess(len(entry.description), 2048, entry.name)
            for path, schema in levels(entry.schema, entry.name):
                with self.subTest(path=path):
                    self.assertLessEqual(set(schema), KEYWORDS)
                    self.assertTrue(schema.get('type') or schema.get('anyOf'), 'needs a type')
                    self.assertNotIsInstance(schema.get('type'), list, 'use anyOf')
                    self.assertTrue(schema.get('type') != 'array' or 'items' in schema, 'an array needs items')
                    self.assertTrue(all(isinstance(value, str) for value in schema.get('enum', ())), 'enum of strings only')
                    self.assertTrue(set(schema.get('required', ())) <= set(schema.get('properties', {})))
                    re.compile(schema.get('pattern', ''))

    def test_every_argument_has_a_description(self):
        missing = [f'{entry.name}.{name}' for entry in registry.listed() for name, item in entry.schema['properties'].items()
                   if not item.get('description')]
        self.assertEqual(missing, [])


if __name__ == '__main__':
    recorded = contract()
    rows = ',\n'.join(f'  {json.dumps(name)}: {json.dumps(tool, sort_keys=True)}' for name, tool in recorded['tools'].items())
    CONTRACT.write_text(f'{{"tools": {{\n{rows}\n}},\n"legacy": {json.dumps(recorded["legacy"])}}}\n')
