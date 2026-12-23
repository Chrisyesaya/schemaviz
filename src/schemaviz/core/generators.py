"""Generator registry and the built-in value generators.

A generator factory receives a :class:`ColumnContext` plus keyword parameters and
returns either a function of the current row or a :class:`Values`. ``Values`` with a
``size`` describe a finite domain, which lets the engine enumerate unique values
instead of guessing.
"""

from __future__ import annotations

import base64
import difflib
import inspect
import random
import string
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from functools import cached_property
from typing import Any, TypeVar, overload

from ..errors import ConfigError
from .checks import Hints
from .model import Column, Kind
from .pools import COUNTRIES, Person, Place, Pools, slugify
from .rng import derive, stream


@dataclass
class ColumnContext:
    """Everything a generator may know about the column it fills."""

    table: str
    column: Column
    rng: random.Random
    pools: Pools
    seed: int
    count: int
    start: datetime
    end: datetime
    hints: Hints = field(default_factory=Hints)
    unique: bool = False


class RowContext:
    """State shared by the columns of one row, so that they agree with each other."""

    def __init__(self, index: int, rng: random.Random, pools: Pools, start: datetime) -> None:
        self.index = index
        self.row: dict[str, Any] = {}
        #: Latest creation time among the parents of this row.
        self.floor = start
        self.created: datetime | None = None
        #: Set when the country is already decided, so that the place agrees with it.
        self.country_code: str | None = None
        #: Foreign key columns -> the values of the referenced row that rules ask for.
        self.parents: dict[tuple[str, ...], dict[str, Any]] = {}
        self._rng = rng
        self._pools = pools

    @cached_property
    def person(self) -> Person:
        return self._pools.person(self._rng)

    @cached_property
    def place(self) -> Place:
        return self._pools.place(self._rng, self.country_code)


RowFunction = Callable[[RowContext], Any]


@dataclass
class Values:
    fn: RowFunction
    #: Number of distinct values, when finite and enumerable through ``at``.
    size: int | None = None
    at: Callable[[int], Any] | None = None


Factory = Callable[..., "Values | RowFunction"]
F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True)
class GeneratorSpec:
    name: str
    factory: Factory
    doc: str
    params: tuple[str, ...]
    required: tuple[str, ...]
    open_params: bool


class Registry:
    def __init__(self) -> None:
        self._specs: dict[str, GeneratorSpec] = {}

    @overload
    def register(self, name: str) -> Callable[[F], F]: ...

    @overload
    def register(self, name: str, factory: F) -> F: ...

    def register(self, name: str, factory: Any = None) -> Any:
        """Register a factory. Works as a call or as a decorator."""

        def add(func: Any) -> Any:
            parameters = list(inspect.signature(func).parameters.values())[1:]
            named = [p for p in parameters if p.kind is not p.VAR_KEYWORD]
            self._specs[name] = GeneratorSpec(
                name=name,
                factory=func,
                doc=(inspect.getdoc(func) or "").split("\n")[0],
                params=tuple(p.name for p in named),
                required=tuple(p.name for p in named if p.default is p.empty),
                open_params=len(named) != len(parameters),
            )
            return func

        return add if factory is None else add(factory)

    def copy(self) -> Registry:
        clone = Registry()
        clone._specs = dict(self._specs)
        return clone

    def names(self) -> list[str]:
        return sorted(self._specs)

    def spec(self, name: str) -> GeneratorSpec:
        if name not in self._specs:
            close = difflib.get_close_matches(name, self._specs, n=1)
            hint = f"Did you mean '{close[0]}'? " if close else ""
            raise ConfigError(
                f"Unknown generator '{name}'.",
                suggestion=f"{hint}List them with: schemaviz generators",
            )
        return self._specs[name]

    def build(self, name: str, ctx: ColumnContext, params: dict[str, Any]) -> Values:
        spec = self.spec(name)
        where = f"{ctx.table}.{ctx.column.name}"
        unknown = [] if spec.open_params else sorted(set(params) - set(spec.params))
        if unknown:
            allowed = ", ".join(spec.params) or "none"
            raise ConfigError(
                f"{where}: generator '{name}' does not accept {', '.join(unknown)}.",
                suggestion=f"Accepted parameters: {allowed}.",
            )
        missing = [p for p in spec.required if p not in params]
        if missing:
            raise ConfigError(f"{where}: generator '{name}' needs {', '.join(missing)}.")
        try:
            built = spec.factory(ctx, **params)
        except (TypeError, ValueError, InvalidOperation, AttributeError) as exc:
            raise ConfigError(f"{where}: invalid parameters for '{name}': {exc}") from exc
        return built if isinstance(built, Values) else Values(built)


registry = Registry()
generator = registry.register


# -- helpers -----------------------------------------------------------------

#: ``max`` under another name, for factories whose public parameter is called max.
_largest = max


def _number(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _span(
    ctx: ColumnContext,
    low: Any,
    high: Any,
    default: tuple[Any, Any],
    step: Decimal,
    limits: tuple[Decimal | None, Decimal | None],
) -> tuple[Decimal, Decimal]:
    """Combine explicit parameters, CHECK bounds, type limits and defaults."""
    lo, hi = _number(low), _number(high)
    floor, ceiling = _number(ctx.hints.minimum), _number(ctx.hints.maximum)
    if floor is not None and not ctx.hints.min_inclusive:
        floor += step
    if ceiling is not None and not ctx.hints.max_inclusive:
        ceiling -= step
    # The strictest limit on each side that the user did not override.
    floor = max((x for x in (floor, limits[0]) if x is not None), default=None)
    ceiling = min((x for x in (ceiling, limits[1]) if x is not None), default=None)
    usual_lo, usual_hi = Decimal(str(default[0])), Decimal(str(default[1]))
    width = usual_hi - usual_lo

    if lo is None:
        lo = usual_lo if floor is None else max(usual_lo, floor)
        top = hi if hi is not None else ceiling
        if top is not None and lo > top:  # the usual range lies above the allowed one
            lo = top - width if floor is None else max(top - width, floor)
    if hi is None:
        hi = usual_hi if usual_hi >= lo else lo + width
        if ceiling is not None:
            hi = min(hi, ceiling)
    if hi < lo:
        raise ValueError(f"the range {lo}..{hi} is empty")
    return lo, hi


def _moment(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except ValueError:
        return None


def _window(ctx: ColumnContext, start: Any, end: Any) -> tuple[datetime, datetime]:
    low = _moment(start) or max(filter(None, [ctx.start, _moment(ctx.hints.minimum)]))
    high = _moment(end) or min(filter(None, [ctx.end, _moment(ctx.hints.maximum)]))
    if start is not None and _moment(start) is None:
        raise ValueError(f"{start!r} is not a date")
    if end is not None and _moment(end) is None:
        raise ValueError(f"{end!r} is not a date")
    if high < low:  # the CHECK bound lies outside the configured window
        if _moment(ctx.hints.minimum):
            high = low + timedelta(days=365)
        else:
            low = high - timedelta(days=365)
    return low, high


def _between(rng: random.Random, low: datetime, high: datetime) -> datetime:
    seconds = max(0, int((high - low).total_seconds()))
    return low.replace(microsecond=0) + timedelta(seconds=rng.randint(0, seconds))


def _from_list(ctx: ColumnContext, items: list[Any]) -> Values:
    return Values(lambda _: ctx.rng.choice(items), len(items), items.__getitem__)


def _pool(ctx: ColumnContext, method: str) -> Values:
    return _from_list(ctx, list(dict.fromkeys(ctx.pools.get(method))))


# -- basic values ------------------------------------------------------------


@generator("constant")
def _constant(ctx: ColumnContext, *, value: Any) -> Values:
    """The same value in every row."""
    return Values(lambda _: value, 1, lambda _: value)


@generator("null")
def _null(ctx: ColumnContext) -> RowFunction:
    """Always NULL."""
    if not ctx.column.nullable:
        raise ValueError("the column is NOT NULL")
    return lambda _: None


@generator("choice")
def _choice(ctx: ColumnContext, *, values: list[Any], weights: list[float] | None = None) -> Values:
    """One of a list of values, optionally weighted."""
    if not isinstance(values, list) or not values:
        raise ValueError("'values' must be a non-empty list")
    if weights is None:
        return _from_list(ctx, values)
    if len(weights) != len(values) or min(weights) < 0 or sum(weights) <= 0:
        raise ValueError("'weights' must match 'values' and contain positive numbers")
    return Values(lambda _: ctx.rng.choices(values, weights)[0], len(values), values.__getitem__)


@generator("sequence")
def _sequence(ctx: ColumnContext, *, start: int = 1, step: int = 1) -> RowFunction:
    """1, 2, 3, ... in row order."""
    return lambda row: start + row.index * step


@generator("integer")
def _integer(ctx: ColumnContext, *, min: Any = None, max: Any = None) -> Values:
    """A whole number between min and max."""
    column = ctx.column
    limits = (_number(column.min_int), _number(column.max_int))
    default = (1, 1000)
    if ctx.unique and min is None and max is None:
        default = (1, _largest(1000, ctx.count * 20))
    low, high = _span(ctx, min, max, default, Decimal(1), limits)
    lo = int(low.to_integral_value(ROUND_CEILING))
    hi = int(high.to_integral_value(ROUND_FLOOR))
    if hi < lo:
        raise ValueError(f"there is no whole number between {low} and {high}")
    return Values(lambda _: ctx.rng.randint(lo, hi), hi - lo + 1, lambda i: lo + i)


@generator("decimal")
def _decimal(
    ctx: ColumnContext, *, min: Any = None, max: Any = None, scale: int | None = None
) -> Values:
    """An exact decimal between min and max, such as an amount of money."""
    digits = scale if scale is not None else ctx.column.scale
    digits = 2 if digits is None else digits
    step = Decimal(1).scaleb(-digits)
    limit = None
    if ctx.column.precision is not None:
        limit = Decimal(10) ** (ctx.column.precision - (ctx.column.scale or 0)) - step
    low, high = _span(ctx, min, max, (1, 1000), step, (None if limit is None else -limit, limit))
    lo = int((low / step).to_integral_value(ROUND_CEILING))
    hi = int((high / step).to_integral_value(ROUND_FLOOR))
    if hi < lo:
        raise ValueError(f"there is no value with {digits} decimals between {low} and {high}")
    return Values(lambda _: ctx.rng.randint(lo, hi) * step, hi - lo + 1, lambda i: (lo + i) * step)


@generator("money")
def _money(ctx: ColumnContext, *, min: Any = None, max: Any = None) -> Values:
    """An amount where small values are more common than large ones."""
    uniform = _decimal(ctx, min=min, max=max)
    size = uniform.size or 1
    at = uniform.at
    if at is None:  # pragma: no cover - decimal is always enumerable
        return uniform
    return Values(lambda _: at(int(size * ctx.rng.random() ** 3)), size, at)


@generator("float")
def _float(
    ctx: ColumnContext, *, min: float | None = None, max: float | None = None
) -> RowFunction:
    """A floating point number between min and max."""
    low, high = _span(ctx, min, max, (0, 1000), Decimal("0.0001"), (None, None))
    lo, hi = float(low), float(high)
    return lambda _: _clamp(round(ctx.rng.uniform(lo, hi), 4), lo, hi)


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


@generator("boolean")
def _boolean(ctx: ColumnContext, *, true_probability: float = 0.5) -> Values:
    """True or false."""
    return Values(lambda _: ctx.rng.random() < true_probability, 2, bool)


@generator("uuid")
def _uuid(ctx: ColumnContext) -> Values:
    """A version 4 shaped UUID derived from the seed."""

    def at(index: int) -> uuid.UUID:
        high = derive(ctx.seed, "uuid", ctx.table, ctx.column.name, index, 0)
        low = derive(ctx.seed, "uuid", ctx.table, ctx.column.name, index, 1)
        return uuid.UUID(int=(high << 64) | low, version=4)

    return Values(lambda row: at(row.index))


@generator("pattern")
def _pattern(ctx: ColumnContext, *, pattern: str) -> Values:
    """Text from a template: '#' is a digit, '?' a capital letter, '*' either one."""
    alphabets = {
        "#": string.digits,
        "?": string.ascii_uppercase,
        "*": string.ascii_uppercase + string.digits,
    }
    slots = [alphabets.get(ch, ch) for ch in str(pattern)]
    size = 1
    for slot in slots:
        size *= len(slot)

    def at(index: int) -> str:
        chars = []
        for slot in reversed(slots):
            index, digit = divmod(index, len(slot))
            chars.append(slot[digit])
        return "".join(reversed(chars))

    return Values(lambda _: "".join(ctx.rng.choice(slot) for slot in slots), size, at)


@generator("json")
def _json(ctx: ColumnContext) -> RowFunction:
    """A small JSON object."""
    tags = ["alpha", "beta", "sample", "synthetic"]
    return lambda _: {
        "synthetic": True,
        "tag": ctx.rng.choice(tags),
        "score": ctx.rng.randint(0, 100),
    }


@generator("binary")
def _binary(ctx: ColumnContext, *, size: int = 16) -> RowFunction:
    """Random bytes."""
    length = min(size, ctx.column.length or size)
    return lambda _: ctx.rng.randbytes(length)


# -- dates and times ---------------------------------------------------------


@generator("timestamp")
def _timestamp(ctx: ColumnContext, *, start: Any = None, end: Any = None) -> RowFunction:
    """A moment inside the configured window."""
    low, high = _window(ctx, start, end)
    return lambda _: _between(ctx.rng, low, high)


@generator("date")
def _date(ctx: ColumnContext, *, start: Any = None, end: Any = None) -> Values:
    """A day inside the configured window."""
    low, high = _window(ctx, start, end)
    first, days = low.date(), (high.date() - low.date()).days + 1
    return Values(
        lambda _: first + timedelta(days=ctx.rng.randrange(days)),
        days,
        lambda i: first + timedelta(days=i),
    )


@generator("time")
def _time(ctx: ColumnContext) -> RowFunction:
    """A time of day."""
    return lambda _: time(ctx.rng.randrange(24), ctx.rng.randrange(60), ctx.rng.randrange(60))


@generator("created_at")
def _created_at(ctx: ColumnContext) -> RowFunction:
    """When the row came to exist: never before the rows it references."""
    low, high = _window(ctx, None, None)

    def draw(row: RowContext) -> datetime:
        if row.created is None:
            row.created = _between(ctx.rng, min(max(low, row.floor), high), high)
        return row.created

    return draw


@generator("after_created")
def _after_created(ctx: ColumnContext, *, max_days: float = 30) -> RowFunction:
    """A moment after the row was created, such as updated_at or shipped_at."""
    low, high = _window(ctx, None, None)

    def draw(row: RowContext) -> datetime:
        base = row.created or max(low, row.floor)
        return _between(ctx.rng, base, max(base, min(high, base + timedelta(days=max_days))))

    return draw


@generator("birth_date")
def _birth_date(ctx: ColumnContext, *, min_age: int = 18, max_age: int = 80) -> Values:
    """A date of birth for an adult at the start of the configured window."""
    first = ctx.start - timedelta(days=int(max_age * 365.25))
    last = ctx.start - timedelta(days=int(min_age * 365.25) + 1)
    return _date(ctx, start=first, end=last)


# -- people ------------------------------------------------------------------


@generator("first_name")
def _first_name(ctx: ColumnContext) -> RowFunction:
    """A given name, shared with the other person columns of the row."""
    return lambda row: row.person.first_name


@generator("last_name")
def _last_name(ctx: ColumnContext) -> RowFunction:
    """A family name, shared with the other person columns of the row."""
    return lambda row: row.person.last_name


@generator("full_name")
def _full_name(ctx: ColumnContext) -> RowFunction:
    """First and last name of the row's person."""
    return lambda row: f"{row.person.first_name} {row.person.last_name}"


@generator("email")
def _email(ctx: ColumnContext, *, domain: str | None = None) -> RowFunction:
    """An address on a reserved example domain that matches the row's person."""
    domains = [domain] if domain else ["example.com", "example.org", "example.net"]
    return lambda row: f"{row.person.handle}@{ctx.rng.choice(domains)}"


@generator("username")
def _username(ctx: ColumnContext) -> RowFunction:
    """A login name that matches the row's person."""
    return lambda row: f"{row.person.handle}{ctx.rng.randint(1, 99)}"


@generator("phone")
def _phone(ctx: ColumnContext) -> RowFunction:
    """A phone number. North American numbers use the reserved 555-01xx block."""
    if ctx.pools.locale in {"en_US", "en_CA"}:
        return lambda _: f"+1{ctx.rng.randint(201, 989)}55501{ctx.rng.randint(0, 99):02d}"
    return _pool(ctx, "phone_number").fn


@generator("job_title")
def _job_title(ctx: ColumnContext) -> Values:
    """A job title."""
    return _pool(ctx, "job")


@generator("company")
def _company(ctx: ColumnContext) -> Values:
    """A company name."""
    return _pool(ctx, "company")


@generator("password_hash")
def _password_hash(ctx: ColumnContext) -> RowFunction:
    """A placeholder in the shape of a bcrypt hash. It matches no password."""
    alphabet = "./" + string.ascii_letters + string.digits
    return lambda _: "$2b$12$" + "".join(ctx.rng.choices(alphabet, k=53))


# -- places ------------------------------------------------------------------


@generator("street_address")
def _street_address(ctx: ColumnContext) -> Values:
    """A street and number."""
    return _pool(ctx, "street_address")


@generator("city")
def _city(ctx: ColumnContext) -> RowFunction:
    """A city that matches the row's state, postal code and country."""
    return lambda row: row.place.city


@generator("state")
def _state(ctx: ColumnContext) -> RowFunction:
    """A state or province; its code when the column is short."""
    short = ctx.column.length is not None and ctx.column.length <= 3
    return lambda row: row.place.state_code if short else row.place.state


@generator("postal_code")
def _postal_code(ctx: ColumnContext) -> RowFunction:
    """A postal code in the format of the row's city."""
    return lambda row: "".join(
        str(ctx.rng.randrange(10)) if ch == "#" else ch for ch in row.place.postal
    )


@generator("country")
def _country(ctx: ColumnContext) -> Values:
    """The country of the row's city; its code when the column is short."""
    if ctx.column.length is not None and ctx.column.length <= 3:
        return _country_code(ctx)
    names = [name for _, name in COUNTRIES]
    return Values(lambda row: row.place.country, len(names), names.__getitem__)


@generator("country_code")
def _country_code(ctx: ColumnContext) -> Values:
    """The ISO 3166 alpha-2 code of the row's city."""
    codes = [code for code, _ in COUNTRIES]
    return Values(lambda row: row.place.country_code, len(codes), codes.__getitem__)


@generator("latitude")
def _latitude(ctx: ColumnContext) -> Values:
    """A latitude."""
    return _decimal(ctx, min=-90, max=90, scale=ctx.column.scale or 6)


@generator("longitude")
def _longitude(ctx: ColumnContext) -> Values:
    """A longitude."""
    return _decimal(ctx, min=-180, max=180, scale=ctx.column.scale or 6)


# -- business and text -------------------------------------------------------

_ADJECTIVES = [
    "Compact",
    "Classic",
    "Durable",
    "Portable",
    "Ergonomic",
    "Lightweight",
    "Premium",
    "Everyday",
    "Modern",
    "Rugged",
    "Slim",
    "Foldable",
    "Wireless",
    "Insulated",
    "Adjustable",
    "Vintage",
]
_MATERIALS = [
    "Oak",
    "Steel",
    "Cotton",
    "Bamboo",
    "Leather",
    "Ceramic",
    "Aluminum",
    "Wool",
    "Glass",
    "Canvas",
    "Cork",
    "Linen",
]
_PRODUCTS = [
    "Desk Lamp", "Backpack", "Water Bottle", "Office Chair", "Notebook", "Coffee Mug",
    "Bookshelf", "Phone Stand", "Travel Bag", "Wall Clock", "Cutting Board", "Throw Blanket",
    "Keyboard Tray", "Picture Frame", "Storage Box", "Side Table", "Lunch Box", "Umbrella",
]  # fmt: skip
_CATEGORIES = [
    "Electronics", "Home & Kitchen", "Books", "Clothing", "Sports & Outdoors", "Toys & Games",
    "Beauty", "Garden", "Office Supplies", "Automotive", "Grocery", "Health", "Music", "Pets",
    "Travel", "Furniture", "Jewelry", "Art & Crafts", "Baby", "Tools",
]  # fmt: skip
_DEPARTMENTS = [
    "Engineering", "Finance", "Human Resources", "Marketing", "Sales", "Customer Support",
    "Operations", "Legal", "Product", "Design", "Research", "Security", "Procurement", "Quality",
]  # fmt: skip
_SUBJECTS = ["The team", "A customer", "The supplier", "Our partner", "The project", "This item"]
_VERBS = ["requested", "confirmed", "completed", "reviewed", "scheduled", "updated", "received"]
_OBJECTS = [
    "the delivery", "a replacement", "the final report", "the quarterly order", "a small change",
    "the installation", "an additional sample", "the new design",
]  # fmt: skip
_ENDINGS = [
    "ahead of schedule", "last week", "without any issues", "after a short delay",
    "as agreed", "for the next release", "during the first visit",
]  # fmt: skip


@generator("product_name")
def _product_name(ctx: ColumnContext) -> Values:
    """A plausible product name."""
    sizes = len(_ADJECTIVES), len(_MATERIALS), len(_PRODUCTS)

    def at(index: int) -> str:
        index, product = divmod(index, sizes[2])
        adjective, material = divmod(index, sizes[1])
        return f"{_ADJECTIVES[adjective]} {_MATERIALS[material]} {_PRODUCTS[product]}"

    size = sizes[0] * sizes[1] * sizes[2]
    return Values(lambda _: at(ctx.rng.randrange(size)), size, at)


@generator("category")
def _category(ctx: ColumnContext) -> Values:
    """A product or content category."""
    return _from_list(ctx, _CATEGORIES)


@generator("department")
def _department(ctx: ColumnContext) -> Values:
    """A department name."""
    return _from_list(ctx, _DEPARTMENTS)


def _sentence(rng: random.Random) -> str:
    return " ".join(rng.choice(part) for part in (_SUBJECTS, _VERBS, _OBJECTS, _ENDINGS))


@generator("title")
def _title(ctx: ColumnContext) -> RowFunction:
    """A short headline."""
    return lambda _: " ".join(ctx.rng.choice(p) for p in (_SUBJECTS, _VERBS, _OBJECTS))


@generator("description")
def _description(ctx: ColumnContext, *, sentences: int = 2) -> RowFunction:
    """One or more plain sentences."""
    return lambda _: " ".join(
        f"{_sentence(ctx.rng)}." for _ in range(ctx.rng.randint(1, max(1, sentences)))
    )


@generator("word")
def _word(ctx: ColumnContext) -> Values:
    """A single word."""
    return _pool(ctx, "word")


@generator("label")
def _label(ctx: ColumnContext) -> RowFunction:
    """A short name of two capitalized words."""
    words = _pool(ctx, "word").fn
    return lambda row: f"{words(row)} {words(row)}".title()


@generator("slug")
def _slug(ctx: ColumnContext) -> RowFunction:
    """A URL slug."""
    product = _product_name(ctx).fn
    return lambda row: slugify(product(row), "-")


@generator("url")
def _url(ctx: ColumnContext) -> RowFunction:
    """A URL on a reserved example domain."""
    slug = _slug(ctx)
    return lambda row: f"https://www.example.com/{slug(row)}"


@generator("ip_address")
def _ip_address(ctx: ColumnContext) -> Values:
    """An IPv4 address from the ranges reserved for documentation."""
    nets = ["192.0.2", "198.51.100", "203.0.113"]
    return Values(
        lambda _: f"{ctx.rng.choice(nets)}.{ctx.rng.randint(1, 254)}",
        len(nets) * 254,
        lambda i: f"{nets[i // 254]}.{i % 254 + 1}",
    )


@generator("token")
def _token(ctx: ColumnContext, *, length: int = 32) -> RowFunction:
    """A random hexadecimal string."""
    size = min(length, ctx.column.length or length)
    return lambda _: "".join(ctx.rng.choices("0123456789abcdef", k=size))


@generator("currency_code")
def _currency_code(ctx: ColumnContext) -> Values:
    """An ISO 4217 currency code."""
    return _from_list(ctx, ["USD", "EUR", "GBP", "IDR", "JPY", "AUD", "CAD", "SGD", "INR", "BRL"])


@generator("language_code")
def _language_code(ctx: ColumnContext) -> Values:
    """An ISO 639-1 language code."""
    return _from_list(ctx, ["en", "es", "fr", "de", "id", "ja", "pt", "it", "nl", "hi"])


@generator("color")
def _color(ctx: ColumnContext) -> Values:
    """A color name."""
    return _from_list(
        ctx, ["Black", "White", "Red", "Blue", "Green", "Yellow", "Gray", "Orange", "Brown", "Navy"]
    )


# -- advanced ----------------------------------------------------------------


@generator("from_parent")
def _from_parent(ctx: ColumnContext, *, column: str, via: str | None = None) -> RowFunction:
    """Copy a column of the referenced row, for example an order total into a payment."""

    def draw(row: RowContext) -> Any:
        for columns, values in row.parents.items():
            if (via is None or via in columns) and column in values:
                return values[column]
        return None

    return draw


@generator("faker")
def _faker(ctx: ColumnContext, *, method: str, **kwargs: Any) -> RowFunction:
    """Any Faker provider method, by name."""
    fake = ctx.pools.faker(ctx.table, ctx.column.name)
    if method.startswith("_") or method.startswith("seed") or not hasattr(fake, method):
        raise ValueError(f"Faker has no provider method '{method}'")
    draw = getattr(fake, method)
    return lambda _: draw(**kwargs)


# -- turning values into what the column accepts -----------------------------


def coerce(value: Any, column: Column) -> Any:
    """Convert a generated value to the column's type, trimming long text."""
    if value is None:
        return None
    kind = column.kind
    if kind in {Kind.STRING, Kind.ENUM}:
        if isinstance(value, datetime):
            value = value.isoformat(sep=" ")
        elif isinstance(value, (date, time)):
            value = value.isoformat()
        elif isinstance(value, bytes):
            value = base64.b64encode(value).decode()
        text = str(value)
        if column.length is not None and column.length < len(text):
            if isinstance(value, uuid.UUID) and column.length >= 32:
                return value.hex
            text = text[: column.length].rstrip()
        return text
    if kind is Kind.INTEGER:
        return int(value)
    if kind is Kind.DECIMAL:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
        return number if column.scale is None else number.quantize(Decimal(1).scaleb(-column.scale))
    if kind is Kind.FLOAT:
        return float(value)
    if kind is Kind.BOOLEAN:
        if isinstance(value, str):
            raise ValueError(f"{value!r} is not a boolean")
        return bool(value)
    if kind is Kind.DATETIME:
        moment = _moment(value)
        if moment is None:
            raise ValueError(f"{value!r} is not a timestamp")
        return moment.replace(tzinfo=timezone.utc) if column.timezone else moment
    if kind is Kind.DATE:
        moment = _moment(value)
        if moment is None:
            raise ValueError(f"{value!r} is not a date")
        return moment.date()
    if kind is Kind.TIME and isinstance(value, str):
        return time.fromisoformat(value)
    if kind is Kind.UUID and isinstance(value, str):
        return uuid.UUID(value)
    return value


__all__ = [
    "ColumnContext",
    "Registry",
    "RowContext",
    "Values",
    "coerce",
    "generator",
    "registry",
    "stream",
]
