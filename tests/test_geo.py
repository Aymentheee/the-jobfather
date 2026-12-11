"""Where to search: regions, aliases, whole-word matching, exclusions."""

from __future__ import annotations

from jobfather.config import LocationCfg
from jobfather.geo import COUNTRIES, REGIONS, GeoFilter, canonical_country, geo_filter


def test_regions_expand_and_exclusions_remove():
    geo = GeoFilter.build(["france"], regions=["Asie du Sud-Est", "south asia"],
                          exclude_countries=["India", "pakistan"])
    assert "France" in geo.countries and "Singapore" in geo.countries
    assert "Bangladesh" in geo.countries
    assert "India" not in geo.countries and "Pakistan" not in geo.countries
    assert {"fr", "sg", "bd"} <= set(geo.iso_codes) and "in" not in geo.iso_codes


def test_aliases_and_cities_match_whole_words():
    geo = GeoFilter.build(["South Korea", "Oman"])
    assert geo.classify("Seoul, Korea") == "allowed"
    assert geo.classify("Pangyo") == "allowed"
    assert geo.classify("Muscat") == "allowed"
    assert geo.classify("Bucharest, Romania") == "unknown"     # "oman" inside "Romania"
    assert geo.classify("Remote - APAC") == "allowed"           # region word, Asia searched
    assert geo.classify("") == "unknown"


def test_only_selected_countries_match():
    geo = GeoFilter.build(["France"])
    assert geo.classify("Paris, France") == "allowed"
    assert geo.classify("Tokyo, Japan") == "unknown"            # no more always-on Asia list
    assert geo.classify("Remote - EMEA") == "allowed"
    assert geo.classify("Remote - APAC") == "unknown"


def test_exclusion_keeps_multi_location_offers():
    geo = GeoFilter.build(["Hong Kong", "Singapore"], exclude_countries=["India"],
                          exclude_locations=["Shenzhen"])
    assert geo.classify("Mumbai, Hong Kong or London") == "allowed"
    assert geo.classify("Remote - APAC, Bangalore") == "excluded"
    assert geo.classify("Bengaluru") == "excluded"
    assert geo.classify("Shenzhen, China") == "excluded"
    assert geo.classify("Indianapolis, IN") == "unknown"        # not India


def test_location_cfg_and_canonical_names():
    cfg = LocationCfg(countries=["Japan"], regions=["Golfe & Moyen-Orient"],
                      exclude_countries=["Israel"])
    eff = cfg.effective_countries()
    assert eff[0] == "Japan" and "Qatar" in eff and "Israel" not in eff
    assert geo_filter(cfg).classify("Doha") == "allowed"
    assert canonical_country("seoul") == "South Korea" and canonical_country("Atlantis") == "Atlantis"
    assert all(c in GeoFilter.build([], regions=[r]).countries for r, cs in REGIONS.items()
               for c in cs)


def test_every_country_is_listed_once():
    assert len(COUNTRIES) >= 195 and {"Rwanda", "Iceland", "Laos", "Uruguay"} <= set(COUNTRIES)
    codes = [code for code, _ in COUNTRIES.values()]
    words = [w for name, (_, aliases) in COUNTRIES.items() for w in [name.lower(), *aliases]]
    assert len(set(codes)) == len(codes) and len(set(words)) == len(words)
    geo = GeoFilter.build(["Niger", "Dominica"])
    assert geo.classify("Niamey, Niger") == "allowed"
    assert geo.classify("Lagos, Nigeria") == "unknown"                # whole words only
    assert geo.classify("Santo Domingo, Dominican Republic") == "unknown"


def test_country_of_names_specific_places_only():
    geo = GeoFilter.build(["Japan", "South Korea"], exclude_countries=["India"])
    assert geo.country_of("Japan, Tokyo") == "Japan" and geo.country_of("Seoul") == "South Korea"
    assert geo.country_of("Remote - APAC") is None and geo.country_of("India") is None
