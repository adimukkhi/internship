"""Resolve place names (Bangalore -> Bengaluru, Assam -> its cities) and tell whether a posting's
location is in the student's preferred places, elsewhere in India, remote, abroad or unknown.

These tables describe geography only. No company or result is hardcoded here.
Abroad detection is tuned for India (SEARCH_LOCATION=IN), the event's audience.
"""
import re
from dataclasses import dataclass, field
from functools import lru_cache

NOT_STATED = "not stated"

COUNTRY_NAMES = {"IN": "India", "US": "United States", "GB": "United Kingdom", "SG": "Singapore",
                 "CA": "Canada", "DE": "Germany", "AE": "United Arab Emirates", "AU": "Australia"}

# alias (lowercase) -> canonical city
ALIASES = {
    "bangalore": "Bengaluru", "bengaluru": "Bengaluru", "blr": "Bengaluru",
    "bombay": "Mumbai", "mumbai": "Mumbai", "navi mumbai": "Navi Mumbai", "thane": "Thane",
    "madras": "Chennai", "chennai": "Chennai",
    "calcutta": "Kolkata", "kolkata": "Kolkata",
    "delhi": "Delhi", "new delhi": "Delhi", "delhi ncr": "Delhi NCR", "ncr": "Delhi NCR",
    "gurgaon": "Gurugram", "gurugram": "Gurugram", "noida": "Noida", "greater noida": "Noida",
    "ghaziabad": "Ghaziabad", "faridabad": "Faridabad",
    "hyderabad": "Hyderabad", "secunderabad": "Hyderabad",
    "pune": "Pune", "poona": "Pune", "nagpur": "Nagpur", "nashik": "Nashik",
    "ahmedabad": "Ahmedabad", "gandhinagar": "Gandhinagar", "surat": "Surat",
    "vadodara": "Vadodara", "baroda": "Vadodara",
    "jaipur": "Jaipur", "jodhpur": "Jodhpur", "udaipur": "Udaipur",
    "lucknow": "Lucknow", "kanpur": "Kanpur", "allahabad": "Prayagraj", "prayagraj": "Prayagraj",
    "varanasi": "Varanasi", "indore": "Indore", "bhopal": "Bhopal", "raipur": "Raipur",
    "chandigarh": "Chandigarh", "mohali": "Mohali", "ludhiana": "Ludhiana",
    "coimbatore": "Coimbatore", "madurai": "Madurai", "vellore": "Vellore",
    "trichy": "Tiruchirappalli", "tiruchirappalli": "Tiruchirappalli",
    "kochi": "Kochi", "cochin": "Kochi", "ernakulam": "Kochi",
    "trivandrum": "Thiruvananthapuram", "thiruvananthapuram": "Thiruvananthapuram",
    "mysore": "Mysuru", "mysuru": "Mysuru", "mangalore": "Mangaluru", "mangaluru": "Mangaluru",
    "hubli": "Hubballi", "hubballi": "Hubballi",
    "visakhapatnam": "Visakhapatnam", "vizag": "Visakhapatnam", "vijayawada": "Vijayawada",
    "bhubaneswar": "Bhubaneswar", "guwahati": "Guwahati", "gauhati": "Guwahati",
    "silchar": "Silchar", "jorhat": "Jorhat", "dibrugarh": "Dibrugarh", "tezpur": "Tezpur",
    "shillong": "Shillong", "patna": "Patna", "ranchi": "Ranchi", "jamshedpur": "Jamshedpur",
    "dehradun": "Dehradun", "panaji": "Goa", "pondicherry": "Puducherry",
    "srinagar": "Srinagar", "jammu": "Jammu", "durgapur": "Durgapur", "kharagpur": "Kharagpur",
}

CITY_STATE = {
    "Bengaluru": "Karnataka", "Mysuru": "Karnataka", "Mangaluru": "Karnataka", "Hubballi": "Karnataka",
    "Mumbai": "Maharashtra", "Navi Mumbai": "Maharashtra", "Thane": "Maharashtra", "Pune": "Maharashtra",
    "Nagpur": "Maharashtra", "Nashik": "Maharashtra",
    "Chennai": "Tamil Nadu", "Coimbatore": "Tamil Nadu", "Madurai": "Tamil Nadu", "Vellore": "Tamil Nadu",
    "Tiruchirappalli": "Tamil Nadu",
    "Kolkata": "West Bengal", "Durgapur": "West Bengal", "Kharagpur": "West Bengal",
    "Delhi": "Delhi", "Delhi NCR": "Delhi", "Gurugram": "Haryana", "Faridabad": "Haryana",
    "Noida": "Uttar Pradesh", "Ghaziabad": "Uttar Pradesh", "Lucknow": "Uttar Pradesh",
    "Kanpur": "Uttar Pradesh", "Prayagraj": "Uttar Pradesh", "Varanasi": "Uttar Pradesh",
    "Hyderabad": "Telangana", "Ahmedabad": "Gujarat", "Gandhinagar": "Gujarat", "Surat": "Gujarat",
    "Vadodara": "Gujarat", "Jaipur": "Rajasthan", "Jodhpur": "Rajasthan", "Udaipur": "Rajasthan",
    "Indore": "Madhya Pradesh", "Bhopal": "Madhya Pradesh", "Raipur": "Chhattisgarh",
    "Chandigarh": "Chandigarh", "Mohali": "Punjab", "Ludhiana": "Punjab",
    "Kochi": "Kerala", "Thiruvananthapuram": "Kerala",
    "Visakhapatnam": "Andhra Pradesh", "Vijayawada": "Andhra Pradesh", "Bhubaneswar": "Odisha",
    "Guwahati": "Assam", "Silchar": "Assam", "Jorhat": "Assam", "Dibrugarh": "Assam", "Tezpur": "Assam",
    "Shillong": "Meghalaya", "Patna": "Bihar", "Ranchi": "Jharkhand", "Jamshedpur": "Jharkhand",
    "Dehradun": "Uttarakhand", "Goa": "Goa", "Puducherry": "Puducherry",
    "Srinagar": "Jammu and Kashmir", "Jammu": "Jammu and Kashmir",
}

STATES = [
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat",
    "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh",
    "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Punjab", "Rajasthan",
    "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
    "Jammu and Kashmir", "Ladakh", "Puducherry", "Chandigarh",
]
STATE_ALIASES = {"orissa": "Odisha", "tn": "Tamil Nadu", "up": "Uttar Pradesh", "mp": "Madhya Pradesh",
                 "wb": "West Bengal", "j&k": "Jammu and Kashmir", "pondicherry": "Puducherry"}

NCR = {"Delhi", "Delhi NCR", "Gurugram", "Noida", "Ghaziabad", "Faridabad"}

FOREIGN_WORDS = [
    "united states", "usa", "u.s.a", "u.s.", "america", "americas", "north america", "latin america",
    "united kingdom", "uk", "england", "scotland", "canada", "mexico", "brazil", "argentina", "chile",
    "colombia", "germany", "france", "ireland", "netherlands", "switzerland", "spain", "italy",
    "portugal", "poland", "sweden", "denmark", "finland", "norway", "austria", "belgium", "czech",
    "czechia", "romania", "hungary", "europe", "emea", "middle east", "africa", "south africa",
    "nigeria", "kenya", "egypt", "israel", "turkey", "uae", "united arab emirates", "dubai",
    "abu dhabi", "saudi arabia", "qatar", "singapore", "malaysia", "indonesia", "philippines",
    "vietnam", "thailand", "japan", "korea", "china", "taiwan", "hong kong", "australia",
    "new zealand", "pakistan", "bangladesh", "sri lanka", "nepal",
    # frequently seen employer hubs abroad
    "seattle", "redmond", "bellevue", "sunnyvale", "mountain view", "san francisco", "palo alto",
    "menlo park", "san jose", "santa clara", "cupertino", "new york", "nyc", "boston", "austin",
    "chicago", "los angeles", "atlanta", "denver", "pittsburgh", "toronto", "vancouver",
    "waterloo", "montreal", "london", "dublin", "berlin", "munich", "paris", "amsterdam",
    "zurich", "zürich", "tel aviv", "taipei", "tokyo", "sydney", "melbourne", "shanghai",
    "beijing", "warsaw", "krakow", "kraków", "madrid", "barcelona",
]
US_STATE = re.compile(
    r",\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|"
    r"NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b")
REMOTE = re.compile(r"\bremote\b|work from home|\bwfh\b|anywhere", re.I)
INDIA = re.compile(r"\bindia\b|\bpan[- ]india\b", re.I)


def _words_regex(words):
    words = sorted(words, key=len, reverse=True)
    return re.compile(r"(?<![a-z])(" + "|".join(re.escape(w) for w in words) + r")(?![a-z])", re.I)


_CITY_RX = _words_regex(ALIASES)
_STATE_RX = _words_regex([s.lower() for s in STATES] + list(STATE_ALIASES))
_FOREIGN_RX = _words_regex(FOREIGN_WORDS)
_UPPER_US = re.compile(r"\b(US|USA)\b")


def country_name(code):
    return COUNTRY_NAMES.get((code or "").upper(), code or "")


def _state_name(raw):
    raw = raw.lower()
    return STATE_ALIASES.get(raw) or next((s for s in STATES if s.lower() == raw), None)


@dataclass
class Place:
    cities: list = field(default_factory=list)    # canonical Indian cities
    states: list = field(default_factory=list)    # Indian states named directly
    india: bool = False
    foreign: list = field(default_factory=list)   # foreign markers found
    remote: bool = False

    @property
    def scope(self):
        if self.india and self.foreign:
            return "mixed"
        if self.india:
            return "india"
        if self.foreign:
            return "abroad"
        if self.remote:
            return "remote"
        return "unknown"

    @property
    def all_states(self):
        return set(self.states) | {CITY_STATE[c] for c in self.cities if c in CITY_STATE}


@lru_cache(maxsize=4096)
def analyse(text):
    """Read a free-text location like 'Taipei; Sunnyvale, CA, USA; Bangalore'."""
    pl = Place()
    if not text or text.strip().lower() == NOT_STATED:
        return pl
    for m in _CITY_RX.finditer(text):
        c = ALIASES[m.group(1).lower()]
        if c not in pl.cities:
            pl.cities.append(c)
    for m in _STATE_RX.finditer(text):
        s = _state_name(m.group(1))
        if s and s not in pl.states:
            pl.states.append(s)
    pl.foreign = sorted({m.group(1).lower() for m in _FOREIGN_RX.finditer(text)})
    # ", TN" could be Tamil Nadu, so US state codes only count when no Indian place was found.
    us = _UPPER_US.search(text) or (not pl.cities and not pl.states and US_STATE.search(text))
    if us and "us" not in pl.foreign:
        pl.foreign.append("us")
    pl.india = bool(pl.cities or pl.states or INDIA.search(text))
    pl.remote = bool(REMOTE.search(text))
    return pl


def resolved_label(text):
    """Canonical rendering for display/export, e.g. 'Bengaluru, Pune' or the original text."""
    pl = analyse(text)
    if pl.cities:
        return ", ".join(pl.cities)
    return (text or NOT_STATED).strip()


def split_user_locations(text):
    parts = re.split(r"[,;\n/|]+", text or "")
    out, seen = [], set()
    for p in parts:
        p = p.strip()
        if p and p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
    return out


@dataclass(frozen=True)
class Prefs:
    cities: frozenset = frozenset()
    states: frozenset = frozenset()
    india_any: bool = False
    remote_ok: bool = False
    unresolved: tuple = ()
    display: tuple = ()        # canonical names in the order typed

    @property
    def any(self):
        return bool(self.cities or self.states or self.india_any or self.unresolved or self.remote_ok)


@lru_cache(maxsize=256)
def parse_preferences(text):
    cities, states, unresolved, display = set(), set(), [], []
    india_any = remote_ok = False
    for raw in split_user_locations(text):
        low = raw.lower()
        if low in ALIASES:
            cities.add(ALIASES[low]); display.append(ALIASES[low])
        elif _state_name(low):
            states.add(_state_name(low)); display.append(_state_name(low))
        elif INDIA.fullmatch(low.strip()):
            india_any = True; display.append("India")
        elif REMOTE.search(low):
            remote_ok = True; display.append("Remote")
        else:
            unresolved.append(raw); display.append(raw)
    return Prefs(frozenset(cities), frozenset(states), india_any, remote_ok, tuple(unresolved), tuple(display))


def describe_input(raw):
    """For the UI: how one typed location will be understood."""
    low = raw.strip().lower()
    if low in ALIASES:
        c = ALIASES[low]
        return {"name": c, "kind": "city", "note": CITY_STATE.get(c, "")}
    if _state_name(low):
        s = _state_name(low)
        return {"name": s, "kind": "state",
                "note": ", ".join(sorted(c for c, st in CITY_STATE.items() if st == s)[:4]) or "whole state"}
    if INDIA.fullmatch(low):
        return {"name": "India", "kind": "country", "note": "anywhere in India"}
    if REMOTE.search(low):
        return {"name": "Remote", "kind": "remote", "note": "remote roles"}
    return {"name": raw.strip(), "kind": "text", "note": "matched as written"}


def match(location_text, work_mode, prefs):
    """Returns (level, label). level: match | remote | home | abroad | unknown."""
    pl = analyse(location_text or "")
    remote = pl.remote or work_mode == "remote"
    if pl.india:
        hit = [c for c in pl.cities if c in prefs.cities]
        if not hit and prefs.cities & NCR:
            hit = [c for c in pl.cities if c in NCR]
        if not hit:
            hit = [s for s in pl.all_states if s in prefs.states]
        if not hit and prefs.india_any:
            hit = ["India"]
        if not hit and prefs.unresolved:
            hit = [u for u in prefs.unresolved if u.lower() in (location_text or "").lower()]
        if hit:
            return "match", f"in {', '.join(hit)}"
        if remote and (prefs.remote_ok or not prefs.any):
            return "remote", "remote"
        where = ", ".join(pl.cities or pl.states) or "India"
        return "home", f"in {where}" + (", not one of your places" if prefs.any else "")
    if pl.foreign:
        return "abroad", f"outside India ({(location_text or '').strip()[:60]})"
    if remote:
        return "remote", "remote"
    if prefs.unresolved and any(u.lower() in (location_text or "").lower() for u in prefs.unresolved):
        return "match", "location matches your preference"
    return "unknown", "location not stated"


def query_places(text, limit=6):
    """Canonical place names to put in search queries (cities and states only)."""
    prefs = parse_preferences(text or "")
    return [d for d in prefs.display if d not in {"India", "Remote"}][:limit]
