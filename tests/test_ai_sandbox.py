"""Code mode sandbox: scripts reach only the given tools and basic builtins, within time, call and size limits."""
import sys
import time
import unittest

from relay_core.ai.registry import sandbox
from relay_core.ai.registry.sandbox import CodeError


def orders(arguments):
    return [{'name': f'SO-{index}', 'amount': index * 10} for index in range(arguments.get('limit', 3))]


def run(code, **limits):
    return sandbox.run(code, {'orders': orders}, **{'seconds': 1, 'max_calls': 3, 'max_chars': 1000, **limits})


class ToolCallTests(unittest.TestCase):
    def test_a_script_calls_tools_with_keywords_and_returns_json_result(self):
        code = ('rows = tools.orders(limit=4)\n'
                'arguments = {"limit": 2}\n'
                'result = {"total": sum(row["amount"] for row in rows), "two": len(tools.orders(**arguments)),\n'
                '          "names": sorted([row["name"] for row in rows], reverse=True)[:2],\n'
                '          "day": datetime.date(2026, 1, 1) + datetime.timedelta(days=1)}')
        self.assertEqual(run(code), {'total': 60, 'two': 2, 'names': ['SO-3', 'SO-2'], 'day': '2026-01-02'})

    def test_no_result_is_null_and_positional_or_unknown_tools_fail(self):
        self.assertIsNone(run('rows = tools.orders()'))
        with self.assertRaisesRegex(CodeError, '^Code failed: TypeError'):
            run('result = tools.orders(2)')
        with self.assertRaisesRegex(CodeError, '^Code failed: TypeError'):
            run('result = tools.customers()')

    def test_a_tool_error_ends_the_script_with_its_message(self):
        def failing(arguments):
            raise ValueError('Tool code changed after approval')
        with self.assertRaisesRegex(CodeError, 'Code failed: ValueError: Tool code changed after approval'):
            sandbox.run('result = tools.orders()', {'orders': failing}, seconds=1, max_calls=3, max_chars=100)


class ForbiddenTests(unittest.TestCase):
    def test_imports_frappe_files_and_introspection_are_refused(self):
        cases = {
            'import os': 'Code failed: ImportError',
            'from frappe import db': 'Code failed: ImportError',
            'result = frappe.db.sql("select 1")': "Code failed: NameError: name 'frappe'",
            'result = open("/etc/hostname").read()': "Code failed: NameError: name 'open'",
            'result = (1).__class__.__mro__': 'Code is not allowed: .*__class__',
            'result = tools.orders.__globals__': 'Code is not allowed: .*__globals__',
            'result = getattr(tools, "orders")': "Code failed: NameError: name 'getattr'",
            'result = type(tools)': "Code failed: NameError: name 'type'",
            'result = "{0.__class__}".format(1)': 'Code failed: SyntaxError: format is an unsafe attribute',
            'result = {"_secret": 1}["_secret"]': 'Code failed: SyntaxError: Key starts with _',
            'result = globals()': "Code failed: NameError: name 'globals'",
            'result = __builtins__': 'Code is not allowed: .*__builtins__',
            'exec("import os")': 'Code is not allowed: .*Exec calls',
            'result = eval("1")': 'Code is not allowed: .*Eval calls',
            'class Escape:\n    pass': 'Code failed: NameError: __build_class__',
            'result = print("x")': "Code failed: NameError: name '_print_'",
        }
        for code, message in cases.items():
            with self.subTest(code=code), self.assertRaisesRegex(CodeError, message):
                run(code)

    def test_try_is_refused_so_a_limit_cannot_be_caught(self):
        for code in ('try:\n    x = 1\nexcept:\n    pass', 'try:\n    x = 1\nfinally:\n    pass'):
            with self.subTest(code=code), self.assertRaisesRegex(CodeError, 'Code is not allowed: .*try statements'):
                run(code)

    def test_a_script_changes_only_its_own_namespaces(self):
        with self.assertRaisesRegex(CodeError, 'Not allowed to write'):
            run('datetime.date.today = None')
        run('datetime.date = None\ntools.orders = None')
        self.assertEqual(run('result = [datetime.date(2026, 1, 2), len(tools.orders())]'), ['2026-01-02', 3])

    def test_result_must_be_small_json_data(self):
        with self.assertRaisesRegex(CodeError, 'more than 1000 characters'):
            run('result = "x" * 2000')
        self.assertEqual(run('result = {"day": datetime.date(2026, 1, 1)}'), {'day': '2026-01-01'})


class LimitTests(unittest.TestCase):
    def test_a_loop_stops_at_the_time_limit(self):
        for code in ('while True:\n    pass',
                     'def spin(value):\n    while True:\n        pass\nresult = sorted([2, 1], key=spin)'):
            started = time.monotonic()
            with self.subTest(code=code), self.assertRaisesRegex(CodeError, '^Code ran out of time$'):
                run(code, seconds=0.2)
            self.assertLess(time.monotonic() - started, 2)

    def test_the_tool_call_limit_ends_the_script(self):
        with self.assertRaisesRegex(CodeError, '^Code made more than 3 tool calls$'):
            run('for index in range(5):\n    tools.orders()')
        self.assertEqual(run('result = [len(tools.orders()) for index in range(3)]'), [3, 3, 3])

    def test_a_tool_call_after_the_deadline_is_refused(self):
        def slow(arguments):
            time.sleep(0.3)
            return 1
        with self.assertRaisesRegex(CodeError, '^Code ran out of time$'):
            sandbox.run('first = tools.slow()\nsecond = tools.slow()', {'slow': slow}, seconds=0.2, max_calls=5,
                        max_chars=100)

    def test_the_previous_trace_function_is_restored(self):
        previous = sys.gettrace()
        with self.assertRaises(CodeError):
            run('while True:\n    pass', seconds=0.05)
        self.assertIs(sys.gettrace(), previous)
