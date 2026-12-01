"""Short scripts whose only way out is the functions they are given. RestrictedPython compiles them with the policy and
guards of Frappe server scripts, but the globals hold no `frappe`, no import, no file or network access and no
`getattr`, `type` or class statements. `safe_exec` itself is not used: it adds Frappe's whole script API and needs
server scripts enabled for the bench."""
import datetime
import json
import sys
import time
import types
from collections.abc import Callable

from frappe.utils.inplacevar import protected_inplacevar
from frappe.utils.safe_exec import FrappeTransformer, _getattr_for_safe_exec, _getitem, _write
from RestrictedPython import compile_restricted
from RestrictedPython.Guards import guarded_iter_unpack_sequence, guarded_unpack_sequence

FILENAME = '<relay-code>'
BUILTINS = {function.__name__: function for function in (
    abs, all, any, bool, dict, enumerate, filter, float, int, isinstance, len, list, map, max, min, range, reversed,
    round, set, sorted, str, sum, tuple, zip, ValueError)}


class Policy(FrappeTransformer):
    """Frappe's server script policy without `try`: a limit raised into the script turns its trace hook off, so the
    script must not be able to catch it and keep running."""

    def visit_Try(self, node):
        self.error(node, 'try statements are not allowed; a failed tool call ends the script with its error')
        return node

    visit_TryStar = visit_Try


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
    # Fresh namespaces per run: a script may reassign their attributes, never another run's.
    scope = {'__builtins__': BUILTINS, 'result': None,
             'datetime': types.SimpleNamespace(date=datetime.date, datetime=datetime.datetime, timedelta=datetime.timedelta),
             'tools': types.SimpleNamespace(**{name: limits.wrap(function) for name, function in functions.items()}),
             '_getattr_': _getattr_for_safe_exec, '_getitem_': _getitem, '_write_': _write, '_getiter_': iter,
             '_iter_unpack_sequence_': guarded_iter_unpack_sequence, '_unpack_sequence_': guarded_unpack_sequence,
             '_inplacevar_': protected_inplacevar, '_apply_': lambda function, *args, **kwargs: function(*args, **kwargs)}
    previous = sys.gettrace()
    sys.settrace(limits.trace)
    try:
        exec(program, scope)  # noqa: S102 - restricted bytecode with the minimal globals above
    except Stop:
        pass
    except CodeError:
        raise
    except Exception as error:
        raise CodeError(f'Code failed: {type(error).__name__}: {error}'[:500]) from None
    finally:
        sys.settrace(previous)
    if limits.stopped:
        raise CodeError(limits.stopped)
    return as_data(scope.get('result'), max_chars)


class Limits:
    """The run's deadline and call budget. Script lines are checked by a trace hook; a running call or one long
    built-in operation is not interrupted."""

    def __init__(self, deadline: float, max_calls: int):
        self.deadline, self.max_calls, self.calls, self.stopped = deadline, max_calls, 0, ''

    def stop(self, reason: str):
        self.stopped = self.stopped or reason
        raise Stop

    def check_time(self):
        if time.monotonic() > self.deadline:
            self.stop('Code ran out of time')

    def trace(self, frame, event, arg):
        return self.trace_line if frame.f_code.co_filename == FILENAME else None

    def trace_line(self, frame, event, arg):
        self.check_time()
        return self.trace_line

    def wrap(self, function: Callable[[dict], object]) -> Callable:
        def call(**arguments):
            self.check_time()
            if self.stopped or self.calls >= self.max_calls:
                self.stop(f'Code made more than {self.max_calls} tool calls')
            self.calls += 1
            return function(arguments)
        return call


def as_data(value, max_chars: int):
    """JSON data within max_chars characters, or a CodeError."""
    try:
        text = json.dumps(value, default=str)
    except (TypeError, ValueError):
        raise CodeError('result must be JSON data') from None
    if len(text) > max_chars:
        raise CodeError(f'result has more than {max_chars} characters; return a smaller summary')
    return json.loads(text)
