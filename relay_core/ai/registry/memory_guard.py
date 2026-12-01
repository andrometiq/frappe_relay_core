"""Memory guards of code mode scripts. Every value a script makes is at most MAX_SIZE items or characters and all the
values it makes count against MAX_TOTAL, so a script cannot fill a web worker's memory. Operations that multiply a
size (`*`, `**`, `<<`, `ljust`, `join`, `replace`, `%` formatting) are checked before they run; copies and joins of
values that already exist are counted after."""
import json
import operator
from collections.abc import Callable

from frappe.utils.inplacevar import protected_inplacevar
from frappe.utils.safe_exec import _getattr_for_safe_exec, _getitem

MAX_SIZE = 100_000
MAX_TOTAL = 1_000_000
MAX_INT_BITS = 100_000
SIZED = (str, bytes, list, tuple, dict, set, frozenset)
SCALARS = (str, bytes, int, float, bool, type(None))
TEXT = (str, bytes)
# Text methods whose result size is an argument, not the text size.
BLOCKED_TEXT_METHODS = frozenset({'ljust', 'rjust', 'center', 'zfill', 'expandtabs', 'translate', 'maketrans'})
# Methods that hand back a value the script already holds.
NOT_NEW = frozenset({'get', 'pop', 'popitem', 'setdefault'})
OPERATORS = {'+': operator.add, '-': operator.sub, '*': operator.mul, '/': operator.truediv, '//': operator.floordiv,
             '%': operator.mod, '**': operator.pow, '<<': operator.lshift, '>>': operator.rshift, '&': operator.and_,
             '|': operator.or_, '^': operator.xor, '@': operator.matmul}


def size(value) -> int:
    return len(value) if isinstance(value, SIZED) else 0


def render(value, limit: int) -> str:
    """JSON text of `value`, built in pieces and refused past `limit` characters, so shared nested values cannot
    expand into a huge text. Unknown objects become their str()."""
    pieces, length = [], 0
    for piece in json.JSONEncoder(default=str).iterencode(value):
        length += len(piece)
        if length > limit:
            raise OverflowError(limit)
        pieces.append(piece)
    return ''.join(pieces)


class MemoryGuard:
    """The size checks of one script run. `stop` ends the run with a reason."""

    def __init__(self, stop: Callable[[str], None]):
        self.stop, self.used = stop, 0

    def charge(self, value, amount: int | None = None):
        """Count a new value against the run's total; refuse a value larger than MAX_SIZE."""
        if size(value) > MAX_SIZE:
            self.stop(f'Code made a value larger than {MAX_SIZE} items or characters')
        self.used += size(value) if amount is None else amount
        if self.used > MAX_TOTAL:
            self.stop(f'Code made more than {MAX_TOTAL} items or characters in total')
        return value

    def check_operation(self, symbol: str, left, right):
        """Refuse an operation whose result would be too large, before it runs."""
        if symbol == '%' and isinstance(left, TEXT):
            self.stop('% formatting is not allowed; use f-strings')
        if symbol == '*':
            count, sequence = (right, left) if isinstance(right, int) else (left, right)
            if isinstance(count, int) and isinstance(sequence, (*TEXT, list, tuple)) and count * len(sequence) > MAX_SIZE:
                self.stop(f'Code made a value larger than {MAX_SIZE} items or characters')
        if not (type(left) is int and type(right) is int):
            return
        bits = {'*': left.bit_length() + right.bit_length(), '**': left.bit_length() * max(right, 0),
                '<<': left.bit_length() + max(right, 0)}.get(symbol, 0)
        if bits > MAX_INT_BITS:
            self.stop(f'Code made a number larger than {MAX_INT_BITS} bits')

    def operate(self, symbol: str, left, right):
        """`left <symbol> right` of a binary operator in the script."""
        self.check_operation(symbol, left, right)
        return self.charge(OPERATORS[symbol](left, right))

    def inplace(self, symbol: str, target, value):
        """`target <symbol>= value`; an in-place change counts only its growth."""
        self.check_operation(symbol[:-1], target, value)
        before = size(target)
        result = protected_inplacevar(symbol, target, value)
        return self.charge(result, size(result) - before if result is target else None)

    def text(self, value):
        """A value inside an f-string: plain values as they are, others as bounded JSON text."""
        if not isinstance(value, SCALARS):
            try:
                value = render(value, MAX_SIZE)
            except (OverflowError, ValueError):
                self.stop(f'Code made a text larger than {MAX_SIZE} characters')
        return self.charge(value)

    def getitem(self, target, key):
        value = _getitem(target, key)
        return self.charge(value) if isinstance(key, slice) else value

    def getattr(self, target, name, default=None):
        value = _getattr_for_safe_exec(target, name, default)
        if not isinstance(target, SIZED) or not callable(value):
            return value
        if isinstance(target, TEXT) and name in BLOCKED_TEXT_METHODS:
            self.stop(f'{name} is not allowed')
        return lambda *args, **kwargs: self.call_method(target, name, value, args, kwargs)

    def call_method(self, target, name, method, args, kwargs):
        if isinstance(target, TEXT) and name == 'join' and args:
            args = (list(args[0]), *args[1:])
            if sum(map(size, args[0])) + len(target) * len(args[0]) > MAX_SIZE:
                self.stop(f'Code made a text larger than {MAX_SIZE} characters')
        if isinstance(target, TEXT) and name == 'replace' and len(args) >= 2 and isinstance(args[0], TEXT):
            count = args[2] if len(args) > 2 and args[2] >= 0 else target.count(args[0])
            if len(target) + count * (len(args[1]) - len(args[0])) > MAX_SIZE:
                self.stop(f'Code made a text larger than {MAX_SIZE} characters')
        before = size(target)
        result = method(*args, **kwargs)
        if size(target) != before:  # list.extend, dict.update and the like grow the target itself.
            self.charge(target, size(target) - before)
        return result if name in NOT_NEW else self.charge(result)

    def builtins(self) -> dict:
        """Builtins that count what they make, with `isinstance` still knowing the wrapped types."""
        def counted(kind):
            return lambda *args, **kwargs: self.charge(kind(*args, **kwargs))

        def bounded_range(*args):
            values = range(*args)
            try:
                too_large = len(values) > MAX_SIZE
            except OverflowError:
                too_large = True
            if too_large:
                self.stop(f'Code made a range larger than {MAX_SIZE} items')
            return values

        def number_sum(values, start=0):
            if not isinstance(start, (int, float)):
                self.stop('sum adds numbers only')
            return sum(values, start)

        def text(value=''):
            return self.text(value) if not isinstance(value, SCALARS) else self.charge(str(value))

        wrapped = {kind: counted(kind) for kind in (dict, list, set, tuple, sorted)}
        wrapped[str] = text
        types = {function: kind for kind, function in wrapped.items() if isinstance(kind, type)}

        def is_instance(value, kinds):
            kinds = tuple(types.get(kind, kind) for kind in kinds) if isinstance(kinds, tuple) else types.get(kinds, kinds)
            return isinstance(value, kinds)

        return {**{kind.__name__: function for kind, function in wrapped.items()}, 'range': bounded_range,
                'sum': number_sum, 'isinstance': is_instance}
