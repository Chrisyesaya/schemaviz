"""A small, safe interpreter for common CHECK constraints.

Expressions are tokenized and parsed into a closed set of nodes. Nothing is ever
passed to ``eval`` or executed as Python. Anything outside the supported grammar
raises :class:`UnsupportedCheck`, which the planner reports to the user.
"""

from __future__ import annotations

import operator
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any


class UnsupportedCheck(Exception):
    """The expression uses syntax this interpreter does not understand."""


@dataclass(frozen=True)
class Node:
    """``op`` names the operation; ``args`` holds child nodes or literal payloads."""

    op: str
    args: tuple[Any, ...] = ()


_TOKEN = re.compile(
    r"""\s*(?:
      (?P<number>\d+\.\d*(?:[eE][+-]?\d+)?|\.\d+|\d+(?:[eE][+-]?\d+)?)
    | (?P<string>(?:[NnEe]|_[a-zA-Z0-9]+\s*)?'(?:[^']|'')*')
    | (?P<quoted>"(?:[^"]|"")+"|`(?:[^`]|``)+`)
    | (?P<word>[A-Za-z_][A-Za-z0-9_$]*)
    | (?P<symbol>::|<>|!=|>=|<=|\|\||[=<>+\-*/%(),.\[\]])
    )""",
    re.VERBOSE,
)
_TYPE_WORDS = {"varying", "precision", "without", "with", "time", "zone", "unsigned", "signed"}
_FUNCTIONS = {
    "length": "length",
    "char_length": "length",
    "character_length": "length",
    "len": "length",
    "lower": "lower",
    "upper": "upper",
    "trim": "trim",
    "btrim": "trim",
    "abs": "abs",
    "coalesce": "coalesce",
}
_COMPARE: dict[str, Callable[[Any, Any], bool]] = {
    "=": operator.eq,
    "<>": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
_FLIP = {"=": "=", "<>": "<>", "<": ">", "<=": ">=", ">": "<", ">=": "<="}


class _Parser:
    def __init__(self, sql: str, columns: Iterable[str]) -> None:
        self.columns = {c.lower(): c for c in columns}
        self.tokens: list[tuple[str, str]] = []
        pos, text = 0, sql.strip()
        while pos < len(text):
            match = _TOKEN.match(text, pos)
            if not match or match.end() == pos:
                raise UnsupportedCheck(f"unexpected text near {text[pos : pos + 20]!r}")
            kind = match.lastgroup or ""
            self.tokens.append((kind, match.group(kind)))
            pos = match.end()
        self.pos = 0

    def parse(self) -> Node:
        node = self.or_()
        if self.pos != len(self.tokens):
            raise UnsupportedCheck(f"unsupported syntax near {self.tokens[self.pos][1]!r}")
        return node

    # -- token helpers -------------------------------------------------------
    def peek(self, offset: int = 0) -> tuple[str, str]:
        index = self.pos + offset
        return self.tokens[index] if index < len(self.tokens) else ("end", "")

    def is_word(self, *words: str) -> bool:
        kind, text = self.peek()
        return kind == "word" and text.lower() in words

    def accept_word(self, *words: str) -> bool:
        if self.is_word(*words):
            self.pos += 1
            return True
        return False

    def accept(self, *symbols: str) -> str | None:
        kind, text = self.peek()
        if kind == "symbol" and text in symbols:
            self.pos += 1
            return text
        return None

    def expect(self, symbol: str) -> None:
        if not self.accept(symbol):
            raise UnsupportedCheck(f"expected {symbol!r} near {self.peek()[1]!r}")

    # -- grammar -------------------------------------------------------------
    def or_(self) -> Node:
        parts = [self.and_()]
        while self.accept_word("or"):
            parts.append(self.and_())
        return parts[0] if len(parts) == 1 else Node("or", tuple(parts))

    def and_(self) -> Node:
        parts = [self.not_()]
        while self.accept_word("and"):
            parts.append(self.not_())
        return parts[0] if len(parts) == 1 else Node("and", tuple(parts))

    def not_(self) -> Node:
        if self.accept_word("not"):
            return Node("not", (self.not_(),))
        return self.predicate()

    def predicate(self) -> Node:
        left = self.sum_()
        if self.accept_word("is"):
            negate = self.accept_word("not")
            if self.accept_word("null"):
                node = Node("isnull", (left,))
            elif self.accept_word("true"):
                node = Node("cmp", ("=", left, Node("lit", (True,))))
            elif self.accept_word("false"):
                node = Node("cmp", ("=", left, Node("lit", (False,))))
            else:
                raise UnsupportedCheck("unsupported IS expression")
            return Node("not", (node,)) if negate else node
        negate = self.accept_word("not")
        if self.accept_word("between"):
            low = self.sum_()
            if not self.accept_word("and"):
                raise UnsupportedCheck("malformed BETWEEN")
            high = self.sum_()
            node = Node("and", (Node("cmp", (">=", left, low)), Node("cmp", ("<=", left, high))))
        elif self.accept_word("in"):
            self.expect("(")
            node = Node("in", (left, *self.list_(")")))
        elif self.accept_word("like"):
            node = Node("like", (left, self.sum_()))
        elif negate:
            raise UnsupportedCheck("unsupported NOT expression")
        else:
            symbol = self.accept("=", "<>", "!=", "<", "<=", ">", ">=")
            if not symbol:
                return left
            symbol = "<>" if symbol == "!=" else symbol
            if self.is_word("any", "all"):
                quantifier = self.peek()[1].lower()
                self.pos += 1
                self.expect("(")
                array = self.sum_()
                self.expect(")")
                if array.op != "array" or (symbol, quantifier) not in {("=", "any"), ("<>", "all")}:
                    raise UnsupportedCheck("unsupported ANY/ALL expression")
                node = Node("in", (left, *array.args))
                return node if symbol == "=" else Node("not", (node,))
            return Node("cmp", (symbol, left, self.sum_()))
        return Node("not", (node,)) if negate else node

    def list_(self, end: str) -> list[Node]:
        items = [self.sum_()]
        while self.accept(","):
            items.append(self.sum_())
        self.expect(end)
        return items

    def sum_(self) -> Node:
        node = self.term()
        while symbol := self.accept("+", "-"):
            node = Node("math", (symbol, node, self.term()))
        return node

    def term(self) -> Node:
        node = self.factor()
        while symbol := self.accept("*", "/", "%"):
            node = Node("math", (symbol, node, self.factor()))
        return node

    def factor(self) -> Node:
        if self.accept("-"):
            return Node("math", ("-", Node("lit", (0,)), self.factor()))
        if self.accept("+"):
            return self.factor()
        node = self.primary()
        while self.accept("::"):
            self.type_name()
        return node

    def type_name(self) -> None:
        kind, _ = self.peek()
        if kind not in {"word", "quoted"}:
            raise UnsupportedCheck("malformed cast")
        self.pos += 1
        while self.is_word(*_TYPE_WORDS):
            self.pos += 1
        if self.accept("("):
            while not self.accept(")"):
                if self.peek()[0] not in {"number", "symbol"} or self.peek()[1] == "(":
                    raise UnsupportedCheck("malformed type")
                self.pos += 1
            while self.is_word(*_TYPE_WORDS):
                self.pos += 1
        while self.accept("["):
            self.expect("]")

    def primary(self) -> Node:
        kind, text = self.peek()
        if kind == "end":
            raise UnsupportedCheck("unexpected end of expression")
        self.pos += 1
        if kind == "number":
            return Node("lit", (int(text) if text.isdigit() else Decimal(text),))
        if kind == "string":
            if text[0] in "Ee" and "\\" in text:
                raise UnsupportedCheck("escaped string literal")
            return Node("lit", (text[text.index("'") + 1 : -1].replace("''", "'"),))
        if kind == "quoted":
            quote = text[0]
            return self.identifier(text[1:-1].replace(quote * 2, quote))
        if text == "(":
            node = self.or_()
            self.expect(")")
            return node
        if text == "[":  # SQL Server identifier
            name = []
            while not self.accept("]"):
                if self.peek()[0] == "end":
                    raise UnsupportedCheck("unterminated identifier")
                name.append(self.peek()[1])
                self.pos += 1
            return self.identifier(" ".join(name))
        if kind != "word":
            raise UnsupportedCheck(f"unsupported syntax near {text!r}")
        word = text.lower()
        if self.peek() == ("symbol", "("):
            return self.call(word)
        if word in {"true", "false"} and word not in self.columns:
            return Node("lit", (word == "true",))
        if word == "null":
            return Node("lit", (None,))
        if word == "array" and self.accept("["):
            return Node("array", tuple(self.list_("]")))
        return self.identifier(text)

    def call(self, word: str) -> Node:
        self.expect("(")
        if word == "cast":
            node = self.or_()
            if not self.accept_word("as"):
                raise UnsupportedCheck("malformed CAST")
            self.type_name()
            self.expect(")")
            return node
        if word not in _FUNCTIONS:
            raise UnsupportedCheck(f"function {word}() is not supported")
        return Node("call", (_FUNCTIONS[word], *self.list_(")")))

    def identifier(self, name: str) -> Node:
        if self.accept("."):  # table-qualified name: keep the last part
            return self.primary()
        if name.lower() not in self.columns:
            raise UnsupportedCheck(f"unknown name {name!r}")
        return Node("col", (self.columns[name.lower()],))


def parse_check(sql: str, columns: Iterable[str]) -> Node:
    """Parse a CHECK expression, or raise :class:`UnsupportedCheck`."""
    text = sql.strip()
    if text.lower().startswith("check"):
        text = text[5:]
    try:
        return _Parser(text, columns).parse()
    except RecursionError as exc:
        raise UnsupportedCheck("expression is nested too deeply") from exc


def referenced_columns(node: Node) -> set[str]:
    if node.op == "col":
        return {node.args[0]}
    return {name for arg in node.args if isinstance(arg, Node) for name in referenced_columns(arg)}


# -- evaluation --------------------------------------------------------------


def _align(left: Any, right: Any) -> tuple[Any, Any]:
    """Bring two values to comparable types, or raise ``TypeError``."""
    if isinstance(left, str) != isinstance(right, str):
        if isinstance(left, str):
            other, text = _align(right, left)
            return text, other
        if isinstance(left, datetime):
            right = datetime.fromisoformat(right)
        elif isinstance(left, date):
            right = date.fromisoformat(right[:10])
        elif isinstance(left, time):
            right = time.fromisoformat(right)
        else:
            right = Decimal(right)
    if isinstance(left, datetime) and isinstance(right, datetime):
        return left.replace(tzinfo=None), right.replace(tzinfo=None)
    if isinstance(left, datetime) and isinstance(right, date):
        return left.replace(tzinfo=None), datetime(right.year, right.month, right.day)
    if isinstance(right, datetime) and isinstance(left, date):
        return datetime(left.year, left.month, left.day), right.replace(tzinfo=None)
    if isinstance(left, float) and isinstance(right, Decimal):
        return left, float(right)
    if isinstance(left, Decimal) and isinstance(right, float):
        return float(left), right
    return left, right


def _like(text: str, pattern: str) -> bool:
    regex = "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in pattern)
    return re.fullmatch(regex, text, re.DOTALL) is not None


def evaluate(node: Node, row: Mapping[str, Any]) -> Any:
    """Evaluate with SQL three-valued logic. ``None`` means NULL or unknown."""
    op, args = node.op, node.args
    if op == "lit":
        return args[0]
    if op == "col":
        return row.get(args[0])
    if op in {"and", "or"}:
        decisive = op == "or"
        unknown = False
        for arg in args:
            value = evaluate(arg, row)
            if value is None:
                unknown = True
            elif bool(value) is decisive:
                return decisive
        return None if unknown else not decisive
    if op == "not":
        value = evaluate(args[0], row)
        return None if value is None else not value
    if op == "isnull":
        return evaluate(args[0], row) is None
    if op == "in":
        options = [Node("cmp", ("=", args[0], item)) for item in args[1:]]
        return evaluate(Node("or", tuple(options)), row)
    if op == "like":
        text, pattern = evaluate(args[0], row), evaluate(args[1], row)
        return None if text is None or pattern is None else _like(str(text), str(pattern))
    if op == "cmp":
        left, right = evaluate(args[1], row), evaluate(args[2], row)
        if left is None or right is None:
            return None
        try:
            left, right = _align(left, right)
            return _COMPARE[args[0]](left, right)
        except (TypeError, ValueError, InvalidOperation):
            return None
    if op == "math":
        left, right = evaluate(args[1], row), evaluate(args[2], row)
        if left is None or right is None:
            return None
        return _math(args[0], left, right)
    if op == "call":
        return _call(args[0], [evaluate(arg, row) for arg in args[1:]])
    raise UnsupportedCheck(f"cannot evaluate {op}")


def _math(symbol: str, left: Any, right: Any) -> Any:
    try:
        if isinstance(left, float) or isinstance(right, float):
            left, right = float(left), float(right)
        if symbol == "+":
            return left + right
        if symbol == "-":
            return left - right
        if symbol == "*":
            return left * right
        if right == 0:
            return None
        # Integer division differs between databases, so stay undecided on inexact results.
        if isinstance(left, int) and isinstance(right, int) and symbol == "/":
            return left // right if left % right == 0 else None
        return left / right if symbol == "/" else left % right
    except (TypeError, ValueError, InvalidOperation):
        return None


def _call(name: str, values: list[Any]) -> Any:
    if name == "coalesce":
        return next((v for v in values if v is not None), None)
    value = values[0]
    if value is None or len(values) != 1:
        return None
    if name == "abs":
        return abs(value) if isinstance(value, (int, float, Decimal)) else None
    text = str(value)
    return {
        "length": len(text),
        "lower": text.lower(),
        "upper": text.upper(),
        "trim": text.strip(),
    }[name]


# -- hints -------------------------------------------------------------------


@dataclass
class Hints:
    """What the constraints of a table say about one column."""

    minimum: Any = None
    min_inclusive: bool = True
    maximum: Any = None
    max_inclusive: bool = True
    choices: list[Any] | None = None
    min_length: int | None = None
    max_length: int | None = None
    #: The column must equal this expression over other columns.
    derived: Node | None = None

    def at_least(self, value: Any, inclusive: bool) -> None:
        if self.minimum is None or value > self.minimum:
            self.minimum, self.min_inclusive = value, inclusive
        elif value == self.minimum:
            self.min_inclusive = self.min_inclusive and inclusive

    def at_most(self, value: Any, inclusive: bool) -> None:
        if self.maximum is None or value < self.maximum:
            self.maximum, self.max_inclusive = value, inclusive
        elif value == self.maximum:
            self.max_inclusive = self.max_inclusive and inclusive

    def restrict(self, values: list[Any]) -> None:
        self.choices = values if self.choices is None else [v for v in self.choices if v in values]


@dataclass
class HintSet:
    columns: dict[str, Hints] = field(default_factory=dict)

    def get(self, column: str) -> Hints:
        return self.columns.setdefault(column, Hints())

    def add(self, node: Node) -> None:
        """Collect everything implied by a constraint that must hold."""
        if node.op == "and":
            for arg in node.args:
                self.add(arg)
        elif node.op == "or":
            self._add_or(node)
        elif node.op == "in" and node.args[0].op == "col":
            values = [_constant(item) for item in node.args[1:]]
            if None not in values:
                self.get(node.args[0].args[0]).restrict(values)
        elif node.op == "cmp":
            self._add_comparison(*node.args)

    def _add_or(self, node: Node) -> None:
        # "x IS NULL OR rule(x)" constrains x whenever it has a value.
        branches = [arg for arg in node.args if arg.op != "isnull"]
        if len(branches) == 1:
            self.add(branches[0])
            return
        # SQL Server stores IN (...) as a chain of equalities.
        values: list[Any] = []
        names: set[str] = set()
        for arg in branches:
            if arg.op != "cmp" or arg.args[0] != "=" or arg.args[1].op != "col":
                return
            value = _constant(arg.args[2])
            if value is None:
                return
            names.add(arg.args[1].args[0])
            values.append(value)
        if len(names) == 1:
            self.get(names.pop()).restrict(values)

    def _add_comparison(self, symbol: str, left: Node, right: Node) -> None:
        if referenced_columns(left) and referenced_columns(right):
            if symbol == "=" and left.op != "col":
                left, right = right, left
            if symbol == "=" and left.op == "col" and left.args[0] not in referenced_columns(right):
                self.get(left.args[0]).derived = right
            return
        if not referenced_columns(left):
            left, right, symbol = right, left, _FLIP[symbol]
        value = _constant(right)
        if value is None:
            return
        if left.op == "col":
            hints = self.get(left.args[0])
            if symbol == "=":
                hints.restrict([value])
            elif symbol in {">", ">="}:
                hints.at_least(value, symbol == ">=")
            elif symbol in {"<", "<="}:
                hints.at_most(value, symbol == "<=")
        elif (
            left.op == "call"
            and left.args[0] == "length"
            and left.args[1].op == "col"
            and isinstance(value, int)
        ):
            hints = self.get(left.args[1].args[0])
            if symbol in {">", ">=", "="}:
                hints.min_length = max(hints.min_length or 0, value + (symbol == ">"))
            if symbol in {"<", "<=", "="}:
                limit = value - (symbol == "<")
                hints.max_length = min(hints.max_length or limit, limit)


def _constant(node: Node) -> Any:
    return None if referenced_columns(node) else evaluate(node, {})
