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
from functools import cache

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
    # Rest of the world (in no region preset). Cities shared with another country or
    # a US state (Kingston, Georgetown, San José, Tripoli, Nassau…) are left out.
    "Macau": ("mo", ["macao"]),
    "Mongolia": ("mn", ["ulaanbaatar"]),
    "North Korea": ("kp", ["pyongyang"]),
    "Laos": ("la", ["lao pdr", "vientiane"]),
    "Myanmar": ("mm", ["burma", "yangon", "naypyidaw"]),
    "Brunei": ("bn", ["brunei darussalam", "bandar seri begawan"]),
    "Timor-Leste": ("tl", ["east timor", "dili"]),
    "Bhutan": ("bt", ["thimphu"]),
    "Maldives": ("mv", []),
    "Afghanistan": ("af", ["kabul"]),
    "Kazakhstan": ("kz", ["almaty", "astana"]),
    "Uzbekistan": ("uz", ["tashkent"]),
    "Kyrgyzstan": ("kg", ["bishkek"]),
    "Tajikistan": ("tj", ["dushanbe"]),
    "Turkmenistan": ("tm", ["ashgabat"]),
    "Iran": ("ir", ["tehran"]),
    "Iraq": ("iq", ["baghdad", "erbil"]),
    "Jordan": ("jo", ["amman"]),
    "Lebanon": ("lb", ["liban", "beirut"]),
    "Syria": ("sy", ["damascus"]),
    "Palestine": ("ps", ["ramallah", "gaza"]),
    "Yemen": ("ye", ["sanaa"]),
    "Georgia": ("ge", ["tbilisi"]),
    "Armenia": ("am", ["yerevan"]),
    "Azerbaijan": ("az", ["baku"]),
    "Cyprus": ("cy", ["nicosia", "limassol"]),
    "Iceland": ("is", ["reykjavik", "reykjavík"]),
    "Greece": ("gr", ["athens", "thessaloniki"]),
    "Malta": ("mt", ["valletta"]),
    "Monaco": ("mc", ["monte carlo"]),
    "Andorra": ("ad", []),
    "Liechtenstein": ("li", ["vaduz"]),
    "San Marino": ("sm", []),
    "Vatican City": ("va", ["holy see", "vatican"]),
    "Slovakia": ("sk", ["bratislava"]),
    "Slovenia": ("si", ["ljubljana"]),
    "Croatia": ("hr", ["zagreb"]),
    "Bosnia and Herzegovina": ("ba", ["bosnia", "sarajevo"]),
    "Serbia": ("rs", ["belgrade"]),
    "Montenegro": ("me", ["podgorica"]),
    "North Macedonia": ("mk", ["macedonia", "skopje"]),
    "Albania": ("al", ["tirana"]),
    "Kosovo": ("xk", ["pristina"]),
    "Bulgaria": ("bg", ["sofia"]),
    "Moldova": ("md", ["chisinau", "chișinău"]),
    "Ukraine": ("ua", ["kyiv", "kiev", "lviv", "kharkiv"]),
    "Belarus": ("by", ["minsk"]),
    "Russia": ("ru", ["russian federation", "moscow", "saint petersburg"]),
    "Latvia": ("lv", ["riga"]),
    "Lithuania": ("lt", ["vilnius", "kaunas"]),
    "Cuba": ("cu", ["havana"]),
    "Jamaica": ("jm", []),
    "Haiti": ("ht", ["port-au-prince"]),
    "Dominican Republic": ("do", ["santo domingo"]),
    "Bahamas": ("bs", ["the bahamas"]),
    "Barbados": ("bb", ["bridgetown"]),
    "Trinidad and Tobago": ("tt", ["port of spain"]),
    "Antigua and Barbuda": ("ag", []),
    "Dominica": ("dm", ["roseau"]),
    "Grenada": ("gd", []),
    "Saint Kitts and Nevis": ("kn", []),
    "Saint Lucia": ("lc", []),
    "Saint Vincent and the Grenadines": ("vc", []),
    "Puerto Rico": ("pr", []),
    "Belize": ("bz", []),
    "Guatemala": ("gt", ["guatemala city"]),
    "Honduras": ("hn", ["tegucigalpa"]),
    "El Salvador": ("sv", ["san salvador"]),
    "Nicaragua": ("ni", ["managua"]),
    "Costa Rica": ("cr", []),
    "Panama": ("pa", []),
    "Venezuela": ("ve", ["caracas"]),
    "Ecuador": ("ec", ["quito", "guayaquil"]),
    "Bolivia": ("bo", []),
    "Paraguay": ("py", ["asunción", "asuncion"]),
    "Uruguay": ("uy", ["montevideo"]),
    "Guyana": ("gy", []),
    "Suriname": ("sr", ["paramaribo"]),
    "Papua New Guinea": ("pg", ["port moresby"]),
    "Fiji": ("fj", ["suva"]),
    "Solomon Islands": ("sb", ["honiara"]),
    "Vanuatu": ("vu", ["port vila"]),
    "Samoa": ("ws", ["apia"]),
    "Tonga": ("to", []),
    "Kiribati": ("ki", []),
    "Tuvalu": ("tv", []),
    "Nauru": ("nr", []),
    "Palau": ("pw", []),
    "Marshall Islands": ("mh", ["majuro"]),
    "Micronesia": ("fm", ["federated states of micronesia"]),
    "Algeria": ("dz", ["algérie", "algiers", "alger", "oran"]),
    "Libya": ("ly", ["benghazi"]),
    "Sudan": ("sd", ["khartoum"]),
    "South Sudan": ("ss", ["juba"]),
    "Ethiopia": ("et", ["addis ababa"]),
    "Eritrea": ("er", ["asmara"]),
    "Djibouti": ("dj", []),
    "Somalia": ("so", ["mogadishu"]),
    "Uganda": ("ug", ["kampala"]),
    "Tanzania": ("tz", ["dar es salaam", "dodoma", "zanzibar"]),
    "Rwanda": ("rw", ["kigali"]),
    "Burundi": ("bi", ["bujumbura", "gitega"]),
    "DR Congo": ("cd", ["democratic republic of the congo", "drc", "kinshasa", "lubumbashi"]),
    "Congo": ("cg", ["republic of the congo", "congo-brazzaville", "brazzaville"]),
    "Gabon": ("ga", ["libreville"]),
    "Equatorial Guinea": ("gq", ["malabo"]),
    "Cameroon": ("cm", ["cameroun", "yaoundé", "yaounde", "douala"]),
    "Central African Republic": ("cf", ["bangui"]),
    "Chad": ("td", ["tchad", "n'djamena"]),
    "Niger": ("ne", ["niamey"]),
    "Mali": ("ml", ["bamako"]),
    "Burkina Faso": ("bf", ["ouagadougou"]),
    "Senegal": ("sn", ["sénégal", "dakar"]),
    "Gambia": ("gm", ["the gambia", "banjul"]),
    "Guinea-Bissau": ("gw", ["bissau"]),
    "Guinea": ("gn", ["guinée", "conakry"]),
    "Sierra Leone": ("sl", ["freetown"]),
    "Liberia": ("lr", ["monrovia"]),
    "Ivory Coast": ("ci", ["côte d'ivoire", "cote d'ivoire", "abidjan"]),
    "Ghana": ("gh", ["accra"]),
    "Togo": ("tg", ["lomé", "lome"]),
    "Benin": ("bj", ["bénin", "cotonou"]),
    "Mauritania": ("mr", ["mauritanie", "nouakchott"]),
    "Cape Verde": ("cv", ["cabo verde", "praia"]),
    "São Tomé and Príncipe": ("st", ["sao tome and principe"]),
    "Angola": ("ao", ["luanda"]),
    "Zambia": ("zm", ["lusaka"]),
    "Zimbabwe": ("zw", ["harare"]),
    "Malawi": ("mw", ["lilongwe"]),
    "Mozambique": ("mz", ["maputo"]),
    "Namibia": ("na", ["windhoek"]),
    "Botswana": ("bw", ["gaborone"]),
    "Lesotho": ("ls", ["maseru"]),
    "Eswatini": ("sz", ["swaziland", "mbabane"]),
    "Madagascar": ("mg", ["antananarivo"]),
    "Mauritius": ("mu", ["maurice", "port louis"]),
    "Seychelles": ("sc", []),
    "Comoros": ("km", ["comores", "moroni"]),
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


@cache
def _country_pattern(country: str) -> re.Pattern | None:
    return _pattern(set(_words(country)))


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

    def country_of(self, location: str | None) -> str | None:
        """The first searched country ``location`` names (aliases and cities count,
        region words such as "APAC" do not)."""
        return next((c for c in self.countries
                     if (p := _country_pattern(c)) and p.search(location or "")), None)


def geo_filter(location_cfg) -> GeoFilter:
    """GeoFilter from a ``LocationCfg``."""
    return GeoFilter.build(location_cfg.countries, location_cfg.regions,
                           location_cfg.exclude_countries, location_cfg.exclude_locations)
