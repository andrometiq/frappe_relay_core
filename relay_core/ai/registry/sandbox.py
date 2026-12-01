"""Short scripts whose only way out is the functions they are given. RestrictedPython compiles them with the policy and
guards of Frappe server scripts, but the globals hold no `frappe`, no import, no file or network access and no
`getattr`, `type` or class statements. `safe_exec` itself is not used: it adds Frappe's whole script API and needs
server scripts enabled for the bench. memory_guard bounds the size of what a script makes."""
import ast
import datetime
import json
import re
import sys
import time
import types
from collections.abc import Callable

from frappe.utils.safe_exec import FrappeTransformer, _write
from RestrictedPython import compile_restricted
from RestrictedPython.Guards import guarded_iter_unpack_sequence, guarded_unpack_sequence

from relay_core.ai.registry.memory_guard import Guarded, MemoryGuard, render

FILENAME = '<relay-code>'
MAX_STEPS = 200_000
BUILTINS = {function.__name__: function for function in (
    abs, all, any, bool, enumerate, filter, float, int, len, map, max, min, reversed, round, zip, ValueError)}
SYMBOLS = {ast.Add: '+', ast.Sub: '-', ast.Mult: '*', ast.Div: '/', ast.FloorDiv: '//', ast.Mod: '%', ast.Pow: '**',
           ast.LShift: '<<', ast.RShift: '>>', ast.BitAnd: '&', ast.BitOr: '|', ast.BitXor: '^', ast.MatMult: '@'}
SPEC = re.compile(r'[<>^=]?[+ -]?[,_]?(\.[0-9])?[dfeg%s]?')


def guard_call(name: str, source: ast.AST, *args: ast.expr) -> ast.Call:
    """`name(*args)` at the position of `source`."""
    call = ast.Call(func=ast.Name(name, ast.Load()), args=list(args), keywords=[])
    return ast.fix_missing_locations(ast.copy_location(call, source))


class Policy(FrappeTransformer):
    """Frappe's server script policy without `try`, with every binary operator, f-string value and unpacking display
    routed through the memory guard. A limit raised into the script turns its trace hook off, so the script must not
    be able to catch it and keep running."""

    def visit_Try(self, node):
        self.error(node, 'try statements are not allowed; a failed tool call ends the script with its error')
        return node

    visit_TryStar = visit_Try

    def visit_BinOp(self, node):
        node = self.node_contents_visit(node)
        return guard_call('_operate_', node, ast.Constant(SYMBOLS[type(node.op)]), node.left, node.right)

    def visit_FormattedValue(self, node):
        node = self.node_contents_visit(node)
        spec = node.format_spec
        if spec and not (all(isinstance(part, ast.Constant) for part in spec.values)
                         and SPEC.fullmatch(''.join(part.value for part in spec.values))):
            self.error(node, 'Use a short f-string format such as :.2f or :, without a width')
        node.value = guard_call('_text_', node.value, node.value)
        return node

    def counted_display(self, node):
        """A display that unpacks other values copies them, so it is counted."""
        node = self.node_contents_visit(node)
        unpacks = (any(isinstance(item, ast.Starred) for item in node.elts) if hasattr(node, 'elts')
                   else None in node.keys)
        if not unpacks or not isinstance(getattr(node, 'ctx', ast.Load()), ast.Load):
            return node
        return guard_call('_charge_', node, node)

    visit_List = visit_Tuple = visit_Set = visit_Dict = counted_display


class CodeError(ValueError):
    """A safe message for the agent: the script was refused, failed, ran too long or made too many calls."""


class Stop(BaseException):
    """Raised into the script at its limit; the script has no way to catch it."""


def run(code: str, functions: dict[str, Callable[[dict], object]], *, seconds: float, max_calls: int,
        max_chars: int) -> object:
    """The script's `result` as JSON data. Each function takes the keyword arguments of one call and returns JSON data;
    the script calls it as `tools.<name>(**arguments)`."""
    try:
        program = compile_restricted(code, filename=FILENAME, policy=Policy)
    except SyntaxError as error:
        problems = error.args[0] if error.args and isinstance(error.args[0], tuple) else (str(error),)
        raise CodeError(('Code is not allowed: ' + '; '.join(problems))[:500]) from None
    limits = Limits(time.monotonic() + seconds, max_calls)
    memory = MemoryGuard(limits.stop)
    # Fresh namespaces per run: a script may reassign their attributes, never another run's.
    scope = {'__builtins__': {**BUILTINS, **memory.builtins()}, 'result': None,
             'datetime': types.SimpleNamespace(date=datetime.date, datetime=datetime.datetime, timedelta=datetime.timedelta),
             'tools': types.SimpleNamespace(**{name: limits.wrap(name, function) for name, function in functions.items()}),
             '_getattr_': memory.getattr, '_getitem_': memory.getitem, '_write_': _write, '_getiter_': iter,
             '_iter_unpack_sequence_': guarded_iter_unpack_sequence, '_unpack_sequence_': guarded_unpack_sequence,
             '_inplacevar_': memory.inplace, '_operate_': memory.operate, '_text_': memory.text,
             '_charge_': memory.charge, '_apply_': lambda function, *args, **kwargs: function(*args, **kwargs)}
    previous = sys.gettrace()
    sys.settrace(limits.trace)
    try:
        exec(program, scope)  # noqa: S102 - restricted bytecode with the minimal globals above
    except Stop:
        pass
    except (CodeError, KeyboardInterrupt, SystemExit):
        raise
    except BaseException as error:  # Also a BaseException the script made itself; none leaves as a server error.
        raise CodeError(f'Code failed: {type(error).__name__}: {error}'[:500]) from None
    finally:
        sys.settrace(previous)
    if limits.stopped:
        raise CodeError(limits.stopped)
    return as_data(scope.get('result'), max_chars)


class Limits:
    """The run's deadline, step and call budgets. Script lines are checked by a trace hook; a running call or one
    long built-in operation is not interrupted."""

    def __init__(self, deadline: float, max_calls: int):
        self.deadline, self.max_calls, self.calls, self.steps, self.stopped = deadline, max_calls, 0, 0, ''

    def stop(self, reason: str):
        self.stopped = self.stopped or reason
        raise Stop

    def check_time(self):
        if time.monotonic() > self.deadline:
            self.stop('Code ran out of time')

    def trace(self, frame, event, arg):
        return self.trace_line if frame.f_code.co_filename == FILENAME else None

    def trace_line(self, frame, event, arg):
        self.steps += 1
        if self.steps > MAX_STEPS:  # Each loop pass is a step, so this also bounds what loops can build.
            self.stop(f'Code ran more than {MAX_STEPS} steps')
        self.check_time()
        return self.trace_line

    def wrap(self, name: str, function: Callable[[dict], object]) -> 'Tool':
        return Tool(self, name, function)

    def call(self, function: Callable[[dict], object], arguments: dict):
        self.check_time()
        if self.stopped or self.calls >= self.max_calls:
            self.stop(f'Code made more than {self.max_calls} tool calls')
        self.calls += 1
        return function(arguments)


class Tool(Guarded):
    """`tools.<name>` of a script: keyword arguments only, within the run's limits."""
    __slots__ = ('_limits', '_name', '_function')

    def __init__(self, limits: Limits, name: str, function: Callable[[dict], object]):
        self._limits, self._name, self._function = limits, name, function

    def __call__(self, **arguments):
        return self._limits.call(self._function, arguments)

    def __repr__(self):
        return f'<tool {self._name}>'


def as_data(value, max_chars: int):
    """JSON data within max_chars characters, or a CodeError."""
    try:
        text = render(value, max_chars)
    except OverflowError:
        raise CodeError(f'result has more than {max_chars} characters; return a smaller summary') from None
    except (TypeError, ValueError):
        raise CodeError('result must be JSON data') from None
    return json.loads(text)
