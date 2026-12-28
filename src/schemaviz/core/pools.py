"""Reference data for coherent people and places.

Names come from Faker in the configured locale. They are drawn into a pool once and
then sampled, which is much faster than calling Faker for every row.
"""

from __future__ import annotations

import random
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from faker import Faker
from faker.config import AVAILABLE_LOCALES

from ..errors import ConfigError
from .rng import derive

POOL_SIZE = 1000


@dataclass(frozen=True)
class Place:
    country_code: str
    country: str
    state: str
    state_code: str
    city: str
    postal: str  # '#' is replaced by a digit


_US = [
    ("California", "CA", "Los Angeles", "900##"),
    ("California", "CA", "San Diego", "921##"),
    ("Colorado", "CO", "Denver", "802##"),
    ("Florida", "FL", "Miami", "331##"),
    ("Georgia", "GA", "Atlanta", "303##"),
    ("Illinois", "IL", "Chicago", "606##"),
    ("Massachusetts", "MA", "Boston", "021##"),
    ("Michigan", "MI", "Detroit", "482##"),
    ("Minnesota", "MN", "Minneapolis", "554##"),
    ("New York", "NY", "New York", "100##"),
    ("New York", "NY", "Buffalo", "142##"),
    ("North Carolina", "NC", "Charlotte", "282##"),
    ("Ohio", "OH", "Columbus", "432##"),
    ("Oregon", "OR", "Portland", "972##"),
    ("Pennsylvania", "PA", "Philadelphia", "191##"),
    ("Tennessee", "TN", "Nashville", "372##"),
    ("Texas", "TX", "Austin", "787##"),
    ("Texas", "TX", "Houston", "770##"),
    ("Utah", "UT", "Salt Lake City", "841##"),
    ("Washington", "WA", "Seattle", "981##"),
]
_OTHERS = [
    ("GB", "United Kingdom", "England", "ENG", "London", "SW1A #AA"),
    ("GB", "United Kingdom", "England", "ENG", "Manchester", "M1 #AB"),
    ("GB", "United Kingdom", "Scotland", "SCT", "Edinburgh", "EH1 #YZ"),
    ("GB", "United Kingdom", "Wales", "WLS", "Cardiff", "CF10 #BH"),
    ("ID", "Indonesia", "DKI Jakarta", "JK", "Jakarta", "10###"),
    ("ID", "Indonesia", "Jawa Barat", "JB", "Bandung", "401##"),
    ("ID", "Indonesia", "Jawa Timur", "JI", "Surabaya", "602##"),
    ("ID", "Indonesia", "DI Yogyakarta", "YO", "Yogyakarta", "552##"),
    ("ID", "Indonesia", "Bali", "BA", "Denpasar", "802##"),
    ("ID", "Indonesia", "Sumatera Utara", "SU", "Medan", "201##"),
    ("DE", "Germany", "Berlin", "BE", "Berlin", "101##"),
    ("DE", "Germany", "Bayern", "BY", "München", "803##"),
    ("DE", "Germany", "Hamburg", "HH", "Hamburg", "200##"),
    ("FR", "France", "Île-de-France", "IDF", "Paris", "750##"),
    ("FR", "France", "Auvergne-Rhône-Alpes", "ARA", "Lyon", "690##"),
    ("ES", "Spain", "Madrid", "MD", "Madrid", "280##"),
    ("ES", "Spain", "Cataluña", "CT", "Barcelona", "080##"),
    ("IT", "Italy", "Lazio", "LAZ", "Roma", "001##"),
    ("IT", "Italy", "Lombardia", "LOM", "Milano", "201##"),
    ("NL", "Netherlands", "Noord-Holland", "NH", "Amsterdam", "10## AB"),
    ("NL", "Netherlands", "Zuid-Holland", "ZH", "Rotterdam", "30## AC"),
    ("BR", "Brazil", "São Paulo", "SP", "São Paulo", "010##-000"),
    ("BR", "Brazil", "Rio de Janeiro", "RJ", "Rio de Janeiro", "200##-000"),
    ("CA", "Canada", "Ontario", "ON", "Toronto", "M5V #A#"),
    ("CA", "Canada", "British Columbia", "BC", "Vancouver", "V6B #A#"),
    ("AU", "Australia", "New South Wales", "NSW", "Sydney", "20##"),
    ("AU", "Australia", "Victoria", "VIC", "Melbourne", "30##"),
    ("IN", "India", "Karnataka", "KA", "Bengaluru", "5600##"),
    ("IN", "India", "Maharashtra", "MH", "Mumbai", "4000##"),
    ("JP", "Japan", "Tokyo", "13", "Tokyo", "100-00##"),
    ("JP", "Japan", "Osaka", "27", "Osaka", "530-00##"),
    ("MX", "Mexico", "Ciudad de México", "CMX", "Ciudad de México", "060##"),
    ("SG", "Singapore", "Singapore", "SG", "Singapore", "0487##"),
    ("CO", "Colombia", "Bogotá D.C.", "DC", "Bogotá", "110###"),
    ("CO", "Colombia", "Antioquia", "ANT", "Medellín", "050###"),
    ("CO", "Colombia", "Valle del Cauca", "VAC", "Cali", "760###"),
    ("CO", "Colombia", "Atlántico", "ATL", "Barranquilla", "080###"),
]
PLACES = [Place("US", "United States", s, sc, c, p) for s, sc, c, p in _US] + [
    Place(*row) for row in _OTHERS
]
COUNTRIES = sorted({(p.country_code, p.country) for p in PLACES})


@dataclass(frozen=True)
class Person:
    first_name: str
    last_name: str

    @property
    def handle(self) -> str:
        first, last = slugify(self.first_name), slugify(self.last_name)
        return ".".join(part for part in (first, last) if part) or "user"


def slugify(text: str, sep: str = "") -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", sep, ascii_text).strip(sep or None)


class Pools:
    """Lazily built, seeded pools for one locale."""

    def __init__(self, seed: int, locale: str) -> None:
        if locale not in AVAILABLE_LOCALES:
            raise ConfigError(
                f"Unknown locale '{locale}'.",
                suggestion="Use a Faker locale such as en_US or id_ID.",
            )
        self.seed = seed
        self.locale = locale
        region = locale.partition("_")[2].upper()
        self.places = [p for p in PLACES if p.country_code == region] or PLACES
        self._pools: dict[str, list[str]] = {}

    def faker(self, *scope: object) -> Any:
        fake = Faker(self.locale)
        fake.seed_instance(derive(self.seed, "faker", self.locale, *scope))
        return fake

    def get(self, method: str) -> list[str]:
        if method not in self._pools:
            draw = getattr(self.faker("pool", method), method)
            self._pools[method] = [str(draw()).replace("\n", ", ") for _ in range(POOL_SIZE)]
        return self._pools[method]

    def person(self, rng: random.Random) -> Person:
        return Person(rng.choice(self.get("first_name")), rng.choice(self.get("last_name")))

    def place(self, rng: random.Random, country_code: str | None = None) -> Place:
        if country_code is not None:
            return rng.choice([p for p in PLACES if p.country_code == country_code] or self.places)
        return rng.choice(self.places)
