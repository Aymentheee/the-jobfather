"""Where to search: region presets, country aliases / major cities, exclusions.

``GeoFilter`` turns ``location`` settings (countries, regions, exclusions) into:
- the effective country list (regions expanded, exclusions removed),
- ISO codes for APIs that filter by country,
- a ``classify(location)`` verdict for free-text locations from job boards.

Matching is on whole words ("india" never matches "Indianapolis", "oman" never
matches "Romania"). A location naming an excluded place is dropped only when it
names no allowed country/city: "Mumbai, Hong Kong or London" stays when India is
excluded and Hong Kong is searched; "Remote - APAC, Bangalore" is dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Region presets (UI labels) -> countries.
REGIONS: dict[str, list[str]] = {
    "Asie de l'Est": ["Japan", "South Korea", "China", "Hong Kong", "Taiwan"],
    "Asie du Sud-Est": ["Singapore", "Malaysia", "Indonesia", "Thailand", "Vietnam",
                        "Philippines", "Cambodia"],
    "Asie du Sud": ["India", "Bangladesh", "Sri Lanka", "Pakistan", "Nepal"],
    "Golfe & Moyen-Orient": ["United Arab Emirates", "Saudi Arabia", "Qatar", "Kuwait",
                             "Bahrain", "Oman", "Israel", "Turkey"],
    "Europe de l'Ouest": ["France", "Germany", "United Kingdom", "Netherlands", "Belgium",
                          "Switzerland", "Ireland", "Luxembourg", "Spain", "Portugal",
                          "Italy", "Austria"],
    "Europe du Nord": ["Sweden", "Denmark", "Norway", "Finland"],
    "Europe de l'Est": ["Poland", "Czech Republic", "Romania", "Hungary", "Estonia"],
    "Amérique du Nord": ["United States", "Canada", "Mexico"],
    "Amérique latine": ["Brazil", "Argentina", "Chile", "Colombia", "Peru"],
    "Océanie": ["Australia", "New Zealand"],
    "Afrique": ["Morocco", "Tunisia", "Egypt", "South Africa", "Nigeria", "Kenya"],
}
# English / short names users may type in config.yaml.
_REGION_ALIASES = {
    "east asia": "Asie de l'Est", "southeast asia": "Asie du Sud-Est",
    "south asia": "Asie du Sud", "middle east": "Golfe & Moyen-Orient",
    "gulf": "Golfe & Moyen-Orient", "western europe": "Europe de l'Ouest",
    "northern europe": "Europe du Nord", "nordics": "Europe du Nord",
    "eastern europe": "Europe de l'Est", "north america": "Amérique du Nord",
    "latin america": "Amérique latine", "oceania": "Océanie", "africa": "Afrique",
}
# Vague multi-country labels boards use, per region family.
_REGION_WORDS = {
    "asia": ["asia", "apac", "asia pacific", "asia-pacific", "sea", "southeast asia"],
    "europe": ["europe", "emea", "eu"],
    "americas": ["americas", "north america", "latam", "latin america"],
    "mena": ["mena", "middle east", "gcc"],
    "oceania": ["anz", "oceania"],
}
_REGION_FAMILY = {
    "Asie de l'Est": "asia", "Asie du Sud-Est": "asia", "Asie du Sud": "asia",
    "Golfe & Moyen-Orient": "mena", "Europe de l'Ouest": "europe", "Europe du Nord": "europe",
    "Europe de l'Est": "europe", "Amérique du Nord": "americas", "Amérique latine": "americas",
    "Océanie": "oceania", "Afrique": "mena",
}

# Country -> (ISO 3166 alpha-2, aliases and major cities, lowercase).
COUNTRIES: dict[str, tuple[str, list[str]]] = {
    "Japan": ("jp", ["tokyo", "osaka", "kyoto", "yokohama", "fukuoka", "nagoya", "sapporo"]),
    "South Korea": ("kr", ["korea", "republic of korea", "seoul", "busan", "incheon", "pangyo",
                           "seongnam"]),
    "China": ("cn", ["prc", "shanghai", "beijing", "shenzhen", "guangzhou", "hangzhou",
                     "chengdu", "suzhou", "wuhan", "nanjing", "xi'an", "dalian"]),
    "Hong Kong": ("hk", ["hong kong sar", "kowloon", "hksar"]),
    "Taiwan": ("tw", ["taipei", "taichung", "kaohsiung", "hsinchu"]),
    "Singapore": ("sg", []),
    "Malaysia": ("my", ["kuala lumpur", "penang", "cyberjaya", "petaling jaya", "johor"]),
    "Indonesia": ("id", ["jakarta", "bandung", "surabaya", "tangerang", "bali"]),
    "Thailand": ("th", ["bangkok", "chiang mai"]),
    "Vietnam": ("vn", ["viet nam", "ho chi minh", "hanoi", "da nang", "saigon"]),
    "Philippines": ("ph", ["manila", "cebu", "makati", "taguig", "pasig"]),
    "Cambodia": ("kh", ["phnom penh"]),
    "India": ("in", ["bangalore", "bengaluru", "mumbai", "delhi", "new delhi", "hyderabad",
                     "chennai", "pune", "gurgaon", "gurugram", "noida", "kolkata", "ahmedabad"]),
    "Bangladesh": ("bd", ["dhaka", "chittagong"]),
    "Sri Lanka": ("lk", ["colombo"]),
    "Pakistan": ("pk", ["karachi", "lahore", "islamabad"]),
    "Nepal": ("np", ["kathmandu"]),
    "United Arab Emirates": ("ae", ["uae", "dubai", "abu dhabi", "sharjah"]),
    "Saudi Arabia": ("sa", ["ksa", "riyadh", "jeddah", "dammam"]),
    "Qatar": ("qa", ["doha"]),
    "Kuwait": ("kw", ["kuwait city"]),
    "Bahrain": ("bh", ["manama"]),
    "Oman": ("om", ["muscat"]),
    "Israel": ("il", ["tel aviv", "jerusalem", "haifa"]),
    "Turkey": ("tr", ["türkiye", "turkiye", "istanbul", "ankara"]),
    "France": ("fr", ["paris", "lyon", "marseille", "toulouse", "lille", "bordeaux", "nantes",
                      "nice", "rennes", "grenoble", "sophia antipolis", "île-de-france"]),
    "Germany": ("de", ["deutschland", "berlin", "munich", "münchen", "hamburg", "frankfurt",
                       "cologne", "köln", "stuttgart", "düsseldorf"]),
    "United Kingdom": ("gb", ["uk", "england", "scotland", "great britain", "london",
                              "manchester", "edinburgh", "cambridge", "oxford", "bristol"]),
    "Netherlands": ("nl", ["the netherlands", "holland", "amsterdam", "rotterdam", "utrecht",
                           "eindhoven", "the hague"]),
    "Belgium": ("be", ["brussels", "bruxelles", "antwerp", "ghent"]),
    "Switzerland": ("ch", ["zurich", "zürich", "geneva", "genève", "lausanne", "basel", "bern"]),
    "Ireland": ("ie", ["dublin", "cork"]),
    "Luxembourg": ("lu", []),
    "Spain": ("es", ["madrid", "barcelona", "valencia", "seville"]),
    "Portugal": ("pt", ["lisbon", "lisboa", "porto"]),
    "Italy": ("it", ["italia", "milan", "milano", "rome", "roma", "turin", "torino"]),
    "Austria": ("at", ["vienna", "wien"]),
    "Sweden": ("se", ["stockholm", "gothenburg", "malmö"]),
    "Denmark": ("dk", ["copenhagen"]),
    "Norway": ("no", ["oslo"]),
    "Finland": ("fi", ["helsinki", "espoo"]),
    "Poland": ("pl", ["warsaw", "warszawa", "krakow", "kraków", "wroclaw", "wrocław"]),
    "Czech Republic": ("cz", ["czechia", "prague", "brno"]),
    "Romania": ("ro", ["bucharest", "cluj"]),
    "Hungary": ("hu", ["budapest"]),
    "Estonia": ("ee", ["tallinn"]),
    "United States": ("us", ["usa", "united states of america", "new york", "san francisco",
                             "seattle", "boston", "austin", "chicago", "los angeles",
                             "mountain view", "palo alto"]),
    "Canada": ("ca", ["toronto", "montreal", "montréal", "vancouver", "ottawa"]),
    "Mexico": ("mx", ["méxico", "mexico city", "guadalajara", "monterrey"]),
    "Brazil": ("br", ["brasil", "são paulo", "sao paulo", "rio de janeiro"]),
    "Argentina": ("ar", ["buenos aires"]),
    "Chile": ("cl", ["santiago"]),
    "Colombia": ("co", ["bogotá", "bogota", "medellín", "medellin"]),
    "Peru": ("pe", ["lima"]),
    "Australia": ("au", ["sydney", "melbourne", "brisbane", "perth", "canberra"]),
    "New Zealand": ("nz", ["auckland", "wellington"]),
    "Morocco": ("ma", ["maroc", "casablanca", "rabat", "marrakech"]),
    "Tunisia": ("tn", ["tunisie", "tunis"]),
    "Egypt": ("eg", ["cairo"]),
    "South Africa": ("za", ["johannesburg", "cape town"]),
    "Nigeria": ("ng", ["lagos", "abuja"]),
    "Kenya": ("ke", ["nairobi"]),
}
_BY_LOWER = {c.lower(): c for c in COUNTRIES}


def canonical_country(name: str) -> str:
    """'south korea' / 'Korea' / 'Seoul' -> 'South Korea'; unknown names unchanged."""
    low = name.strip().lower()
    if low in _BY_LOWER:
        return _BY_LOWER[low]
    for country, (_, aliases) in COUNTRIES.items():
        if low in aliases:
            return country
    return name.strip()


def canonical_region(name: str) -> str | None:
    low = name.strip().lower()
    for region in REGIONS:
        if region.lower() == low:
            return region
    return _REGION_ALIASES.get(low)


def _words(country: str) -> list[str]:
    _, aliases = COUNTRIES.get(country, ("", []))
    return [country.lower(), *aliases]


def _pattern(tokens: set[str]) -> re.Pattern | None:
    if not tokens:
        return None
    alts = "|".join(re.escape(t) for t in sorted(tokens, key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{alts})(?![\w-])", re.I)


@dataclass
class GeoFilter:
    countries: list[str]                      # effective, canonical
    excluded: list[str] = field(default_factory=list)
    _allowed: re.Pattern | None = None
    _regional: re.Pattern | None = None
    _blocked: re.Pattern | None = None

    @classmethod
    def build(cls, countries: list[str], regions: list[str] | None = None,
              exclude_countries: list[str] | None = None,
              exclude_locations: list[str] | None = None) -> GeoFilter:
        region_names = [r for r in (canonical_region(x) for x in regions or []) if r]
        wanted = [canonical_country(c) for c in countries]
        wanted += [c for r in region_names for c in REGIONS[r]]
        excluded = [canonical_country(c) for c in exclude_countries or []]
        effective = [c for c in dict.fromkeys(wanted) if c not in excluded]

        families = {_REGION_FAMILY[r] for r in region_names}
        families |= {_REGION_FAMILY[r] for r, cs in REGIONS.items()
                     if any(c in cs for c in effective)}
        blocked = {w for c in excluded for w in _words(c)}
        blocked |= {x.strip().lower() for x in exclude_locations or [] if x.strip()}
        geo = cls(countries=effective, excluded=excluded)
        geo._allowed = _pattern({w for c in effective for w in _words(c)})
        geo._regional = _pattern({w for f in families for w in _REGION_WORDS[f]})
        geo._blocked = _pattern(blocked)
        return geo

    @property
    def iso_codes(self) -> list[str]:
        return sorted({COUNTRIES[c][0] for c in self.countries if c in COUNTRIES})

    def classify(self, location: str | None) -> str:
        """'allowed' | 'excluded' | 'unknown' for a free-text job location."""
        loc = location or ""
        specific = bool(self._allowed and self._allowed.search(loc))
        if self._blocked and self._blocked.search(loc) and not specific:
            return "excluded"
        if specific or (self._regional and self._regional.search(loc)):
            return "allowed"
        return "unknown"


def geo_filter(location_cfg) -> GeoFilter:
    """GeoFilter from a ``LocationCfg``."""
    return GeoFilter.build(location_cfg.countries, location_cfg.regions,
                           location_cfg.exclude_countries, location_cfg.exclude_locations)
