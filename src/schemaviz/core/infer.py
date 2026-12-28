"""Choose a generator for a column from its constraints, name and type."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Any

from .checks import Hints
from .model import Column, Kind, Table

TEXT = {Kind.STRING}
NUMERIC = {Kind.INTEGER, Kind.DECIMAL, Kind.FLOAT}
EXACT = {Kind.DECIMAL, Kind.FLOAT}
MOMENT = {Kind.DATETIME, Kind.DATE, Kind.STRING}


@dataclass(frozen=True)
class Choice:
    generator: str
    params: dict[str, Any] = field(default_factory=dict)
    #: Why this generator was chosen: "check", "enum", "name" or "type".
    source: str = "type"


_RULES: list[tuple[str, set[Kind], str, dict[str, Any]]] = [
    # people
    (r"(^|_)e?mail(_address)?$", TEXT, "email", {}),
    (r"^(first|given|fore)_?name$", TEXT, "first_name", {}),
    (r"^middle_?name$", TEXT, "first_name", {}),
    (r"^(last|family|sur)_?name$", TEXT, "last_name", {}),
    (r"^(full|display|contact|customer|recipient|author|employee|holder)_?name$", TEXT, "full_name", {}),
    (r"^(user_?name|login|handle|nick_?name)$", TEXT, "username", {}),
    (r"(^|_)(phone|mobile|telephone|cell)(_?(number|no))?$", TEXT, "phone", {}),
    (r"^(job_?title|position|occupation)$", TEXT, "job_title", {}),
    (r"(^|_)(password|passwd|pwd)(_?hash)?$", TEXT, "password_hash", {}),
    (r"^(birth_?da(te|y)|date_of_birth|dob|birth_?date)$", MOMENT, "birth_date", {}),
    (r"^gender$", TEXT, "choice", {"values": ["female", "male", "other"]}),
    # places
    (r"(^|_)(street(_?address)?|address(_?line)?(_?1)?)$", TEXT, "street_address", {}),
    (r"(^|_)(city|town)$", TEXT, "city", {}),
    (r"(^|_)(province|region|state)$", TEXT, "state", {}),
    (r"(^|_)(postal|post|zip)(_?code)?$", TEXT, "postal_code", {}),
    (r"(^|_)country_?(code|iso)$", TEXT, "country_code", {}),
    (r"(^|_)country(_?name)?$", TEXT, "country", {}),
    (r"^(lat|latitude)$", EXACT, "latitude", {}),
    (r"^(lng|lon|long|longitude)$", EXACT, "longitude", {}),
    # time
    (r"^(created|inserted|registered|signed_up|joined|placed|ordered|added|submitted|published|"
     r"opened|started|hired|issued|paid|occurred)(_?(at|on|date|time))?$", MOMENT, "created_at", {}),
    (r"^(order|created?|creation|registration|signup|join|start|hire|purchase|invoice|issue|"
     r"payment|transaction|event)_?(date|time|timestamp)$", MOMENT, "created_at", {}),
    (r"(_at|_on|_date|_until|_time)$", {Kind.DATETIME, Kind.DATE}, "after_created", {}),
    (r"_at$", TEXT, "after_created", {}),
    # money and numbers
    (r"(^|_)(price|cost|amount|total|subtotal|balance|fee|salary|revenue|budget|tax|payment)"
     r"(_?(amount|usd|eur))?$", EXACT, "money", {"_range": (1, 1000)}),
    (r"(^|_)(discount|rate|percent(age)?|pct)$", EXACT, "decimal", {"_range": (0, 1)}),
    (r"(^|_)(price|cost|amount|total|balance)(_?(cents|minor))?$", {Kind.INTEGER}, "money_int", {}),
    (r"(^|_)(quantity|qty)$", NUMERIC, "integer", {"_range": (1, 10)}),
    (r"(^|_)(stock|inventory|on_hand)(_?(quantity|qty|count|level))?$", NUMERIC, "integer", {"_range": (0, 500)}),
    (r"^age$", NUMERIC, "integer", {"_range": (18, 80)}),
    (r"(^|_)(rating|stars)$", NUMERIC, "integer", {"_range": (1, 5)}),
    (r"(^|_)(score|percent(age)?|progress)$", NUMERIC, "integer", {"_range": (0, 100)}),
    (r"(^|_)year$", {Kind.INTEGER}, "integer", {"_range": (2000, 2025)}),
    (r"(^|_)month$", {Kind.INTEGER}, "integer", {"_range": (1, 12)}),
    (r"(^|_)day$", {Kind.INTEGER}, "integer", {"_range": (1, 28)}),
    (r"(^|_)(line|position|sort|display|seq)(_?(no|number|order|index))?$", {Kind.INTEGER}, "integer", {"_range": (1, 20)}),
    (r"(^|_)(views|clicks|visits|attempts|count)$", {Kind.INTEGER}, "integer", {"_range": (0, 5000)}),
    # flags
    (r"^(is|has)_?(active|enabled|verified|valid|available)$|^(active|enabled)$", {Kind.BOOLEAN}, "boolean", {"true_probability": 0.9}),
    (r"^(is_?)?(deleted|archived|blocked|banned|suspended|admin)$", {Kind.BOOLEAN}, "boolean", {"true_probability": 0.05}),
    # business and text
    (r"^(company|organi[sz]ation|employer|supplier|vendor|manufacturer|brand)(_?name)?$", TEXT, "company", {}),
    (r"^product_?name$", TEXT, "product_name", {}),
    (r"^(category|genre)(_?name)?$", TEXT, "category", {}),
    (r"^department(_?name)?$", TEXT, "department", {}),
    (r"^(title|subject|headline|summary)$", TEXT, "title", {}),
    (r"(^|_)(description|bio|body|content|notes?|comments?|message|details|about|text)$", TEXT, "description", {}),
    (r"(^|_)slug$", TEXT, "slug", {}),
    (r"(^|_)(url|uri|website|link|homepage)$", TEXT, "url", {}),
    (r"(^|_)ip(_?addr(ess)?)?$", TEXT, "ip_address", {}),
    (r"(^|_)currency(_?code)?$", TEXT, "currency_code", {}),
    (r"^(language|lang|locale)(_?code)?$", TEXT, "language_code", {}),
    (r"^(time_?zone|tz)$", TEXT, "faker", {"method": "timezone"}),
    (r"^colou?r$", TEXT, "color", {}),
    (r"(^|_)(token|api_?key|secret|checksum|hash|digest)$", TEXT, "token", {}),
    (r"(^|_)(uuid|guid)$", TEXT, "uuid", {}),
    (r"^payment_?method$", TEXT, "choice", {"values": ["card", "bank_transfer", "cash", "e_wallet"]}),
    (r"(^|_)(sku|code|reference|ref|serial(_?number)?|barcode)$", TEXT, "code", {}),
]  # fmt: skip
_COMPILED = [(re.compile(pattern), kinds, name, params) for pattern, kinds, name, params in _RULES]

_NAME_BY_TABLE = [
    (r"(user|customer|client|person|people|employee|member|author|contact|patient|student|"
     r"teacher|driver|staff|manager|guest|subscriber|account_holder)", "full_name"),
    (r"(categor|genre|topic|tag)", "category"),
    (r"department", "department"),
    (r"countr", "country"),
    (r"(city|cities)", "city"),
    (r"(region|state|province)", "state"),
    (r"(product|item|article|good)", "product_name"),
    (r"(compan|store|shop|supplier|vendor|organi[sz]ation|brand|tenant|warehouse|branch|account)", "company"),
]  # fmt: skip


def snake(name: str) -> str:
    """customerId, CustomerID and customer-id all become customer_id."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def infer(table: Table, column: Column, hints: Hints, *, unique: bool, count: int) -> Choice:
    if hints.choices:
        return Choice("choice", {"values": list(hints.choices)}, "check")
    if column.enum_values:
        return Choice("choice", {"values": list(column.enum_values)}, "enum")

    name = snake(column.name)
    named = _by_name(table, name, column, hints, unique=unique, count=count)
    return named or _by_type(table, column, hints, unique=unique, count=count)


def infer_item(table: Table, column: Column, item: Column) -> Choice:
    """What fills one element of an array. "tags" holds things that are called "tag"."""
    name = re.sub(r"(?<=[^s])s$", "", re.sub(r"ies$", "y", snake(column.name)))
    if item.kind in TEXT and re.search(r"(^|_)(tag|label|keyword)$", name):
        return Choice("word")
    choice = infer(table, replace(item, name=name), Hints(), unique=False, count=0)
    # A headline per element would be odd.
    return Choice("word") if choice == Choice("title") else choice


def _ranged(generator: str, low: Any, high: Any, hints: Hints) -> Choice:
    """Use a name-based range, except where a CHECK constraint is stricter."""
    floor, ceiling = _as_decimal(hints.minimum), _as_decimal(hints.maximum)
    params: dict[str, Any] = {}
    if (floor is None or floor < high) and (ceiling is None or ceiling > low):
        if floor is None or floor < low:
            params["min"] = low
        if ceiling is None or ceiling > high:
            params["max"] = high
    return Choice(generator, params, "name")


def _as_decimal(value: Any) -> Decimal | None:
    try:
        return None if value is None else Decimal(str(value))
    except InvalidOperation:
        return None


def _by_name(
    table: Table, name: str, column: Column, hints: Hints, *, unique: bool, count: int
) -> Choice | None:
    kind = column.kind
    if name in {"name", f"{snake(table.name).rstrip('s')}_name"} and kind in TEXT:
        for pattern, generator in _NAME_BY_TABLE:
            if re.search(pattern, snake(table.name)):
                return Choice(generator, {}, "name")
    for regex, kinds, generator, params in _COMPILED:
        if kind not in kinds or not regex.search(name):
            continue
        if generator == "code":
            return _code(column, hints, unique=unique, count=count, source="name")
        if generator == "money_int":
            return _ranged("integer", 100, 100_000, hints)
        if "_range" in params:
            if unique:
                break
            low, high = params["_range"]
            if generator == "integer" and kind in EXACT and name.endswith(("rating", "score")):
                generator = "decimal"
            return _ranged(generator, low, high, hints)
        return Choice(generator, dict(params), "name")
    if kind in TEXT and re.search(r"(^|_)(name|label)$", name) and (column.length or 99) >= 20:
        return Choice("label", {}, "name")
    if name in {"status", "state"} and kind in TEXT and not column.has_default:
        return Choice("choice", {"values": ["active", "inactive", "pending"]}, "name")
    return None


def _code(column: Column, hints: Hints, *, unique: bool, count: int, source: str) -> Choice:
    """A short code, long enough to hold ``count`` distinct values when it must be unique."""
    room = min(x for x in (column.length, hints.max_length, 8) if x is not None)
    width = max(1, room, hints.min_length or 0)
    pattern = "*" * width
    if width >= 6:
        pattern = "???" + "#" * (width - 3)
        if unique and 26**3 * 10 ** (width - 3) < count * 4:
            pattern = "*" * width
    return Choice("pattern", {"pattern": pattern}, source)


def _by_type(table: Table, column: Column, hints: Hints, *, unique: bool, count: int) -> Choice:
    kind = column.kind
    in_key = column.name in table.primary_key
    if kind is Kind.INTEGER:
        if table.primary_key == (column.name,):
            return Choice("sequence")
        if in_key and hints.minimum is None and hints.maximum is None:
            return Choice("integer", {"min": 1, "max": max(20, count)})
        return Choice("integer")
    if kind is Kind.STRING:
        width = hints.max_length or column.length
        if in_key or unique or snake(column.name).endswith("_id") or snake(column.name) == "id":
            roomy = column.length is None or column.length >= 32
            if roomy and in_key and hints.max_length is None:
                return Choice("uuid")
            return _code(column, hints, unique=unique or in_key, count=count, source="type")
        if width is not None and width < 12:
            return _code(column, hints, unique=False, count=count, source="type")
        return Choice("title")
    simple = {
        Kind.DECIMAL: "decimal",
        Kind.FLOAT: "float",
        Kind.BOOLEAN: "boolean",
        Kind.DATE: "date",
        Kind.TIME: "time",
        Kind.DATETIME: "timestamp",
        Kind.UUID: "uuid",
        Kind.JSON: "json",
        Kind.BINARY: "binary",
        Kind.INTERVAL: "duration",
        Kind.ARRAY: "array",
    }
    return Choice(simple.get(kind, "unsupported"))
