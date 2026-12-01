"""Code mode sandbox: scripts reach only the given tools and basic builtins, within time, call and size limits."""
import sys
import time
import unittest
from unittest.mock import patch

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
        self.enterContext(patch.object(sandbox, 'MAX_STEPS', 10**9))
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


class MemoryTests(unittest.TestCase):
    def test_size_multiplying_operations_are_refused_before_they_run(self):
        cases = {
            'result = "x" * 10**9': 'value larger than 100000',
            'result = [0] * 10**9': 'value larger than 100000',
            'result = 10 ** 10 ** 8': 'number larger than 100000 bits',
            'result = 1 << 10**9': 'number larger than 100000 bits',
            'x = 7\nfor index in range(30):\n    x = x * x': 'number larger than 100000 bits',
            'result = "a".ljust(10**9)': 'ljust is not allowed',
            'result = ("a" * 1000).replace("a", "b" * 1000)': 'text larger than 100000',
            'result = ",".join(["x" * 90000] * 90000)': 'text larger than 100000',
            'result = "%0999999999d" % 1': '% formatting is not allowed',
            'result = list(range(10**12))': 'range larger than 100000',
            'result = sum([[1]] * 10, [])': 'sum adds numbers only',
        }
        for code, message in cases.items():
            with self.subTest(code=code), self.assertRaisesRegex(CodeError, message):
                run(code)

    def test_doubling_is_stopped_at_the_value_size(self):
        for code in ('x = "ab"\nfor index in range(40):\n    x = x + x',
                     'x = [1]\nfor index in range(40):\n    x += x',
                     'x = [1]\nfor index in range(40):\n    x.extend(x)',
                     'x = [1]\nfor index in range(40):\n    x = [*x, *x]'):
            with self.subTest(code=code), self.assertRaisesRegex(CodeError, 'larger than 100000|in total'):
                run(code)

    def test_copies_count_against_the_run_total(self):
        for copy in ('list(big)', 'big[:]', '[*big]', 'sorted(big)', 'str(big)'):
            code = f'big = list(range(9000))\nkeep = []\nfor index in range(200):\n    keep.append({copy})'
            with self.subTest(copy=copy), self.assertRaisesRegex(CodeError, 'items or characters in total'):
                run(code)

    def test_shared_nesting_cannot_expand_into_text(self):
        nested = 'a = [1]\nfor index in range(60):\n    a = [a, a]\n'
        for code, message in ((nested + 'result = str(a)', 'text larger than 100000'),
                              (nested + 'result = f"{a}"', 'text larger than 100000'),
                              (nested + 'result = a', 'result has more than 1000 characters')):
            with self.subTest(code=code), self.assertRaisesRegex(CodeError, message):
                run(code)

    def test_loop_steps_are_bounded(self):
        with self.assertRaisesRegex(CodeError, 'Code ran more than 200000 steps'):
            run('keep = []\nwhile True:\n    keep.append(1)', seconds=30)

    def test_f_string_widths_are_refused(self):
        for code in ('result = f"{1:>999999999}"', 'width = 9\nresult = f"{1:>{width}}"'):
            with self.subTest(code=code), self.assertRaisesRegex(CodeError, 'Code is not allowed: .*f-string format'):
                run(code)

    def test_everyday_code_still_works(self):
        code = ('rows = tools.orders(limit=5)\n'
                'names = [row["name"] for row in rows if isinstance(row, dict) and isinstance(row["amount"], (int, float))]\n'
                'total = 0\n'
                'for row in rows:\n'
                '    total += row["amount"]\n'
                'names += ["SO-X"]\n'
                'counts = {}\n'
                'counts["all"] = counts.get("all", 0) + len(rows)\n'
                'result = {"names": "-".join(names), "total": f"{total / 3:.2f}", "label": f"{names[0]!r} " + str(5),\n'
                '          "parts": "a,b".split(","), "top": sorted(rows, key=lambda row: -row["amount"])[0]["name"],\n'
                '          "counts": counts, "pairs": dict(zip(["a"], [1])), "unique": sorted(set([3, 1, 3]))}')
        self.assertEqual(run(code), {'names': 'SO-0-SO-1-SO-2-SO-3-SO-4-SO-X', 'total': '33.33', 'label': "'SO-0' 5",
                                     'parts': ['a', 'b'], 'top': 'SO-4', 'counts': {'all': 5}, 'pairs': {'a': 1},
                                     'unique': [1, 3]})


class EscapeTests(unittest.TestCase):
    def test_size_argument_methods_of_any_value_are_refused(self):
        for code in ('result = (0).to_bytes(300_000_000, "big")', 'result = len((0).to_bytes)',
                     'result = "a".center(10**9)'):
            with self.subTest(code=code), self.assertRaisesRegex(CodeError, 'is not allowed'):
                run(code)

    def test_methods_of_every_value_are_counted(self):
        code = 'big = list(range(9000))\nkeep = []\nfor index in range(200):\n    keep.append(big.copy())'
        with self.assertRaisesRegex(CodeError, 'in total'):
            run(code)
        self.assertEqual(run('result = [datetime.date(2026, 1, 2).isoformat(), (255).bit_length()]'), ['2026-01-02', 8])

    def test_mro_and_base_exceptions_end_as_code_errors(self):
        with self.assertRaisesRegex(CodeError, 'mro is not allowed'):
            run('raise ValueError.mro()[2]("x")')
        with self.assertRaisesRegex(CodeError, 'mro is not allowed'):
            run('result = datetime.date.mro()')
        with self.assertRaisesRegex(CodeError, '^Code failed: BaseError: raised'):
            sandbox.run('result = tools.escape()', {'escape': lambda arguments: (_ for _ in ()).throw(BaseError('raised'))},
                        seconds=1, max_calls=1, max_chars=100)

    def test_tools_and_methods_show_no_internals(self):
        self.assertEqual(run('result = [f"{tools.orders}", str(tools.orders), str([1].append)]'),
                         ['<tool orders>', '<tool orders>', '<method append>'])
        self.assertEqual(run('a = [1]\nfor index in range(60):\n    a = [a, a]\ntools.x = a\n'
                             'result = [f"{tools}", str(ValueError(a)), str(map(len, a)), str(datetime.date(2026, 1, 2))]'),
                         ['<SimpleNamespace>', '<ValueError>', '<map>', '2026-01-02'])


class BaseError(BaseException):
    """A BaseException that is not the sandbox's own stop."""
