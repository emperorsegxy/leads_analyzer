"""People's names and job titles: how they're written, and when two of them mean the same."""

import re
import unicodedata
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field

# ── Names ────────────────────────────────────────────────────────────

_MARK = r"[\u0300-\u036f]*"
_CAPITALS = "".join(char for char in map(chr, [*range(0x41, 0x530), *range(0x1E00, 0x2000)]) if char.isupper())
_UPPER = rf"[{_CAPITALS}]{_MARK}"
_LOWER = rf"[^\W\d_{_CAPITALS}]{_MARK}"
_APOSTROPHE = "['’‘ʼʻ]"
# The capital inside McAllister or DeShawn. Any other one is more likely a brand, such as LinkedIn.
_PREFIX = r"(?:Mc|Mac|Fitz|De|Del|Della|Des|Di|Da|Du|La|Le|Lo|Van|Von|Vander|Ter|Jo|Mary)"
_WORD = rf"(?:{_PREFIX}(?=[{_CAPITALS}]))?{_UPPER}(?:{_LOWER})+"
# The two letters after the apostrophe keep the 's of "Sarah Bennett's team" out of the name.
_PIECE = rf"(?:{_UPPER}(?:{_LOWER})*{_APOSTROPHE}(?:{_WORD}|(?:{_LOWER}){{2,}})|{_WORD})"
_NAME_WORD = rf"{_PIECE}(?:[-‐‑]{_PIECE})*"
# "e" and "y" are left out, because they also join two people.
_JOINING = (
    r"(?:van|der|den|de|la|las|los|del|della|dello|di|da|do|dos|das|du|von|zu|zur|ten|ter|te|af|av|"
    r"bin|ibn|bint|binti|al|el|le|lo)"
)
_LATER_WORD = rf"(?:(?:al|el|as|ash|ad|ar|an|az|ul|ur)[-‐‑]|(?:d|dell|l){_APOSTROPHE})?{_NAME_WORD}"
NAME_START = r"(?<![\w\u0300-\u036f])"
NAME_END = r"(?![\w\u0300-\u036f])"
NAME = (
    rf"{NAME_START}{_NAME_WORD}(?:\s+{_UPPER}\.)?"
    rf"(?:\s+(?:{_JOINING}\s+){{0,3}}{_LATER_WORD})+{NAME_END}"
)
PERSON_NAME_RE = re.compile(rf"({NAME})")
CAPITALISED = rf"{_UPPER}[\w'’&\u0300-\u036f-]*"

# Letters that don't come apart into a plain letter and an accent.
_PLAIN_LETTERS = str.maketrans(
    {"ø": "o", "ł": "l", "đ": "d", "ð": "d", "ħ": "h", "ı": "i", "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th", "ŋ": "n"}
)
_SPELLED_OUT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ø": "oe", "å": "aa"})


def fold(text: str) -> str:
    """Lower case, without accents."""
    text = (text or "").lower()
    if text.isascii():
        return text
    apart = unicodedata.normalize("NFD", text)
    return "".join(char for char in apart if not unicodedata.combining(char)).translate(_PLAIN_LETTERS)


def name_key(name: str) -> str:
    """A name as it's compared: O’Brien, O'Brien and OBrien are one, and so are Chloé and Chloe."""
    text = re.sub(rf"(?<=\w){_APOSTROPHE}(?=\w)", "", fold(name))
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def _holds(words: list[str], part: list[str]) -> bool:
    return any(words[at : at + len(part)] == part for at in range(len(words) - len(part) + 1))


def names_match(contact_name: str, found_name: str) -> bool:
    """Whether two spellings are one person. One can leave out a name the other gives."""

    def spellings(name: str) -> list[list[str]]:
        whole = unicodedata.normalize("NFC", (name or "").lower())
        # Müller is also written Mueller.
        return [key.split() for key in {name_key(name), name_key(whole.translate(_SPELLED_OUT))} if key]

    return any(
        _holds(ours, theirs) or _holds(theirs, ours)
        for ours in spellings(contact_name)
        for theirs in spellings(found_name)
    )


def find_name(line: str, name: str) -> list[tuple[int, int]]:
    """Where a line gives this exact name, whatever its accents, capitals or alphabet."""
    words = name_key(name).split()
    if len(words) < 2 or " ".join(words) not in name_key(line):
        return []
    plain, places = [], []
    for place, char in enumerate(line):
        if char in _APOSTROPHE[1:-1]:
            continue
        for letter in fold(char):
            plain.append(letter)
            places.append(place)
    found = re.finditer(r"(?<!\w)" + r"[\W_]{1,3}".join(map(re.escape, words)) + r"(?!\w)", "".join(plain))
    spans = []
    for match in found:
        end = places[match.end() - 1] + 1
        while end < len(line) and unicodedata.combining(line[end]):
            end += 1
        spans.append((places[match.start()], end))
    return spans


# Places of two words or more, which look just like a first name and a surname.
PLACES = frozenset(
    """
    abu dhabi|addis ababa|antigua and barbuda|baden wurttemberg|baton rouge|belo horizonte|benin city|bosnia herzegovina|
    buenos aires|burkina faso|cabo verde|cape coast|cape town|cape verde|costa rica|cote divoire|dar es salaam|
    dominican republic|el paso|el salvador|equatorial guinea|fort lauderdale|fort worth|guinea bissau|hong kong|
    ho chi minh|ho chi minh city|ile de france|ivory coast|johor bahru|kansas city|kota kinabalu|kuala lumpur|la paz|la plata|
    las palmas|las vegas|long beach|long island|los angeles|mexico city|milton keynes|monte carlo|nizhny novgorod|
    nova scotia|palma de mallorca|panama city|papua new guinea|playa del carmen|porto alegre|port elizabeth|
    port harcourt|port louis|port moresby|port of spain|porto novo|puerto rico|punta cana|quezon city|rhode island|
    rio de janeiro|rio grande do sul|salt lake city|san antonio|san diego|san francisco|san jose|san juan|san marino|
    san salvador|santa barbara|santa cruz|santa fe|santa monica|santiago de chile|santiago de compostela|
    santo domingo|sao paulo|sao tome|saudi arabia|sierra leone|silicon valley|sri lanka|st albans|st louis|tel aviv|
    trinidad and tobago|victoria island|walvis bay
    """.replace("\n", "").replace("  ", "").split("|")
)
_COMPASS = {
    "north", "south", "east", "west", "northern", "southern", "eastern", "western", "central", "greater", "new",
}
_ORGANISATIONS = {
    "university", "universidad", "universidade", "universite", "universitat", "institute", "instituto", "institut",
    "banco", "banque", "banca", "societe", "sociedad", "sociedade", "compagnie", "compania", "companhia", "grupo",
    "groupe", "gruppe", "fundacion", "fundacao", "fondation", "foundation", "ministerio", "ministere", "camara",
    "credit", "credito", "caisse", "hopital", "gmbh", "ltda", "sarl",
}


def names_a_place_or_organisation(name: str) -> bool:
    words = name_key(name).split()
    return " ".join(words) in PLACES or words[:1] and words[0] in _COMPASS or bool(_ORGANISATIONS.intersection(words))


# ── Reading a title in a line ────────────────────────────────────────

# What a department or a director looks after, in any trade.
_AREA_WORDS = """
    academic|account|accounts|accounting|administration|administrative|admissions|advertising|agency|analytics|
    architecture|art|artistic|assets?|audit|banking|beverage|brand|building|business|buying|campaigns?|care|catering|channel|
    client|clinical|commercial|communications?|community|company|compliance|construction|consumer|content|corporate|
    country|creative|credit|culinary|curriculum|customer|data|delivery|dental|design|development|digital|distribution|
    e-?commerce|editorial|education|energy|engineering|enterprise|environmental|estates?|events?|experience|export|
    external affairs|affairs|facilit(?:y|ies)|farm|fashion|film|finance|financial|fleet|food|funeral|fundraising|
    general counsel|global|group|growth|guest|health|hospitality|hr|human|import|industrial|information|innovation|
    insurance|international|investments?|investor|it|kitchen|knowledge|laboratory|learning|leasing|legal|lending|
    lettings|logistics|maintenance|manufacturing|market|marketing|media|medical|merchandising|mining|music|
    national|network|nursing|operating|operational|operations|outreach|partnerships?|patient|payments?|people|performance|
    pharmacy|planning|plant|policy|portfolio|practice|pre-?school|procurement|production|products?|programmes?|
    programs?|projects?|property|public|purchasing|quality|r&d|real estate|recruitment|regional|regulatory|relations?|
    relationships?|research|resources|retail|revenue|risk|safety|sales|science|scientific|security|services?|site|
    social|software|solutions?|sourcing|sports?|stores?|strategic|strategy|studio|success|supply chain|support|
    sustainability|talent|tax|technical|technology|tourism|tours?|trade|trading|training|transformation|transport|
    travel|treasury|visual|warehouse|web|wellness|wholesale
""".replace("\n", "").replace(" " * 4, "")
_A = "(?:" + _AREA_WORDS.replace(" ", r"\s+") + ")"
# Bounded, so a long menu of departments can't slow the search down.
_AREA = rf"{_A}(?:\s+{_A}){{0,4}}\b"
_AREAS = rf"{_AREA}(?:\s*(?:&|/|\band\b)\s*{_AREA}){{0,3}}"
_AREA_LIST = rf"{_AREA}(?:\s*(?:&|/|,|\band\b)\s*{_AREA}){{0,5}}"
_AFTER = rf"(?:(?:\s*[,–—-]\s*|\s+(?:(?:of|for)\s+)?){_AREA_LIST})?"
_CASED = rf"(?-i:{CAPITALISED})"
# A department we don't list, such as Radiology. It stops before "at Northwind" and before the next person.
_ANY_AREA = rf"(?:{_AREA_LIST}|\w[\w'’&-]*(?:\s+{_CASED}){{0,3}}(?:\s*(?:&|\band\b)\s*{_CASED}(?!\s+{_CASED}))?)"
# Kinds of work that turn "principal" and "partner" into another job, such as Principal Engineer.
_OTHER_JOB = (
    r"(?!\s+(?:consultant|engineer|architect|analyst|designer|developer|surveyor|scientist|investigator|researcher|"
    r"planner|teacher|lecturer|associate|adviser|advisor|manager|operator|director|officer|agency|programme?)\b)"
)

_CHIEF = rf"Chief\s+(?:{_AREAS}|(?-i:[A-Z])[a-z]+(?:\s+(?-i:[A-Z])[a-z]+)?)\s+Officer"
# Everyday words as well as titles, so they count only right beside the name.
_EVERYDAY = (
    r"(?:Managing\s+|Senior\s+|Founding\s+|General\s+|Equity\s+)?Partner" + _OTHER_JOB + "|"
    r"(?:Co-?)?Owner" + _OTHER_JOB + "|Proprietor|Principal" + _OTHER_JOB + "|"
    rf"(?:(?:(?:Non[\s-]*)?Executive|{_AREAS})\s+)?Director(?:[\s-]+General\b(?!\s+Manager))?{_AFTER}"
)
TITLE_PHRASE_RE = re.compile(
    # Without the first word, a Deputy CEO would read as the CEO.
    r"\b((?:(?:Deputy|Acting|Interim|Assistant|Associate|Vice(?![\s-]+President)|Former|Ex|Senior|Group)[\s-]+){0,2}(?:"
    r"Chief\s+Executive(?:\s+Officer)?|"
    rf"{_CHIEF}|"
    r"CEO|CFO|COO|CTO|CMO|(?-i:CIO|CPO|CRO|CCO|CSO|CDO|CHRO|CISO)|"
    r"Co-?Founder|Founder|"
    r"Managing\s+Director(?:\s*/\s*CEO)?|"
    # On its own, MD after a name is often a doctor.
    r"(?-i:MD)(?=\s*(?:/|&|\band\b)\s*(?:CEO|Chief\s+Executive))|(?<=CEO/)(?-i:MD)|(?<=CEO\s/\s)(?-i:MD)|(?<=CEO\s&\s)(?-i:MD)|"
    r"(?<=Group\s)(?-i:MD)|(?<=Deputy\s)(?-i:MD)|"
    rf"(?:Vice[\s-]+President|(?-i:[SEA]?VP)){_AFTER}|"
    r"President|"
    r"Chair(?:man|woman|person)?|"
    r"Country\s+Manager|"
    rf"Head(?:\s*,\s*|\s+of\s+(?:the\s+)?){_ANY_AREA}|(?-i:Head)\s+{_AREA_LIST}|"
    rf"Team\s+Lead(?:(?:\s*,\s*|\s+of\s+){_AREA_LIST})?|"
    rf"General\s+Manager{_AFTER}|"
    rf"{_EVERYDAY}"
    r"))(?!\w)",
    re.IGNORECASE,
)
_EVERYDAY_RE = re.compile(
    rf"(?:(?:Deputy|Acting|Interim|Assistant|Associate|Former|Ex|Senior|Group)[\s-]+){{0,2}}(?:{_EVERYDAY})", re.IGNORECASE
)
_HONORIFIC = r"(?:(?:Dr|Mr|Mrs|Ms|Miss|Prof|Professor|Engr|Arc|Sir|Dame|Chief)\.?\s+)?"
_AFTER_NAME_RE = re.compile(
    r"[\s*_]*(?:(?:[,(\[–—:|-]|(?<=\s)(?:is|was|as|became))[\s*_]*)"
    r"(?:(?:is|was|as|became|currently|now|the|our|its|their|a|an|new|current|appointed|named|made)\s+)*|"
    r"\s+(?:(?:has\s+been|was|is)\s+)?(?:appointed|named|made|promoted\s+to)\s+(?:(?:the|our|its|their|a|an)\s+)?|.{0,48}\bas\s+(?:(?:the|our|its|their|a|an)\s+)?",
    re.IGNORECASE,
)
_BEFORE_NAME_RE = re.compile(rf"[\s*_]*[,:–—-]?[\s*_]*{_HONORIFIC}", re.IGNORECASE)
_UNLISTED_AREA_RE = re.compile(rf"^([\s*_]*[,(–—:|-][\s*_]*)((?:{CAPITALISED}\s+|and\s+|&\s+){{1,4}})$")
_JOINED_RE = re.compile(r"\s*(?:,?\s*(?:&|\band\b)|[/+|,])\s*(?:the\s+)?", re.IGNORECASE)
_EMPLOYER_RE = re.compile(r"\s+(?:of|at|for|with|de|du|da|chez)\s+(?:the\s+)?", re.IGNORECASE)


@dataclass
class TitleSpan:
    start: int
    end: int
    text: str
    everyday: bool


def find_titles(line: str, name_spans: list[tuple[int, int]]) -> list[TitleSpan]:
    """The titles in a line, with joined ones such as "Founder & CEO" kept whole."""
    found: list[TitleSpan] = []
    starts, ends = sorted(start for start, _stop in name_spans), sorted(stop for _start, stop in name_spans)
    for match in TITLE_PHRASE_RE.finditer(line):
        start, end = match.span(1)
        everyday = bool(_EVERYDAY_RE.fullmatch(match[1]))
        last = found[-1] if found else None
        at = bisect_right(ends, start) - 1
        before = ends[at] if at >= 0 else None
        if everyday and before is not None and not (last and last.end > before):
            if more := _UNLISTED_AREA_RE.match(line[before:start]):
                start = before + more.end(1)
        if last and _JOINED_RE.fullmatch(line[last.end : start]):
            # "Tom Reed, CEO, and CFO Sarah Bennett" is two people's titles.
            following = starts[bisect_left(starts, end) :][:1]
            earlier = ends[: bisect_right(ends, last.start)][-1:]
            next_name = following and "," not in line[end : following[0]] and _BEFORE_NAME_RE.fullmatch(line[end : following[0]])
            last_name = earlier and _AFTER_NAME_RE.fullmatch(line[earlier[0] : last.start])
            if not (next_name and last_name):
                found[-1] = TitleSpan(last.start, end, line[last.start : end], last.everyday and everyday)
                continue
        found.append(TitleSpan(start, end, line[start:end], everyday))
    return found


def title_fits(line: str, name: tuple[int, int], title: TitleSpan) -> bool:
    """Whether the words between a name and a title let them belong together."""
    if name[1] <= title.start:
        between = line[name[1] : title.start]
        if re.match(rf"{_APOSTROPHE}s\b(?!.*\bas\b)", between):  # "Sarah Bennett's boss, CEO Tom Reed"
            return False
        # "She joined from Harbour Homes as CEO"
        if re.match(r"\s+as\b", between) and re.search(r"\b(?:joined|left|from|at|with|for|of)\s+$", line[max(0, name[0] - 12) : name[0]]):
            return False
        return not title.everyday or bool(_AFTER_NAME_RE.fullmatch(between))
    between = line[title.end : name[0]]
    # "CEO of Société Générale", and "our partner Harbour Homes"
    if _EMPLOYER_RE.fullmatch(between) or title.text.lower() == "partner":
        return False
    return not title.everyday or bool(_BEFORE_NAME_RE.fullmatch(between))


# ── Comparing titles ─────────────────────────────────────────────────

_SHORT = {
    "md": "managing director", "gmd": "group managing director", "gceo": "group ceo", "vp": "vice president",
    "svp": "senior vice president", "evp": "executive vice president", "avp": "assistant vice president",
    "gm": "general manager", "hr": "human resources", "people": "human resources", "it": "information technology",
    "bd": "business development", "ops": "operations", "mktg": "marketing", "mgr": "manager", "dir": "director",
    "exec": "executive", "sr": "senior", "snr": "senior", "jr": "junior", "dep": "deputy", "asst": "assistant",
    "ex": "former", "cofounder": "co founder", "coowner": "co owner", "chairman": "chair", "chairwoman": "chair",
    "chairperson": "chair", "proprietor": "owner", "financial": "finance", "operating": "operations",
    "operational": "operations", "technical": "technology", "tech": "technology", "programme": "program",
}
# Some short forms stand for more than one job, and any of them can be meant.
_CHIEFS = {
    "cfo": ("finance",), "coo": ("operations",), "cto": ("technology",), "cmo": ("marketing", "medical"),
    "cio": ("information", "investment", "innovation"), "cpo": ("product", "human resources", "procurement", "privacy"),
    "cro": ("revenue", "risk"), "cco": ("commercial", "customer", "compliance", "communications", "creative"),
    "cso": ("strategy", "security", "sustainability", "sales", "scientific"), "cdo": ("data", "digital", "design"),
    "chro": ("human resources",), "ciso": ("information security",),
}
_TOP = (
    ("managing", "director"), ("managing", "partner"), ("co", "founder"), ("co", "owner"),
    ("ceo",), ("founder",), ("owner",), ("chair",), ("partner",), ("principal",),
)
_WITH_AREA = (("vice", "president"), ("general", "manager"), ("head",), ("director",), ("manager",), ("lead",))
_RANKS = {"deputy", "assistant", "associate", "acting", "interim", "former", "senior", "junior", "vice", "executive", "non"}
_FILLER = {"the", "a", "an", "new", "current", "our", "its", "team", "department", "division", "unit", "function"}
_CUT_RE = re.compile(r"\b(?:at|since|who|which|with|from|where|has|is|was|in)\b.*")
_JOIN_RE = re.compile(r"(\s+[–—-]\s+|[,;()|]|[–—]|[/&+]|\band\b)")
_ONE_AREA_RE = re.compile(rf"\b{_A}\b", re.IGNORECASE)


@dataclass(frozen=True)
class Role:
    level: str
    ranks: frozenset[str] = frozenset()
    # The department. A short form such as CMO has several it could be.
    areas: tuple[frozenset[str], ...] = field(default=(frozenset(),))


def _area(words: list[str] | str) -> frozenset[str]:
    words = words.split() if isinstance(words, str) else words
    return frozenset(word if word.endswith("ss") or len(word) < 4 else word.removesuffix("s") for word in words)


def _words(text: str) -> list[str]:
    plain = re.sub(r"[^\w\s]|_", " ", re.sub(_APOSTROPHE, " ", text))
    plain = re.sub(r"\bco (founder|owner)\b", r"co\1", plain)
    return [part for word in plain.split() for part in _SHORT.get(word, word).split() if part not in _FILLER]


def _read_role(text: str) -> tuple[Role | None, list[str]]:
    """The job one part of a title names, or None and its words when it names no level."""
    words = _words(text)
    if "to" in words:  # "Assistant to the CEO"
        return Role(" ".join(words)), words
    cut = next((at for at, word in enumerate(words) if word in {"of", "for"}), len(words))
    before, after = words[:cut], words[cut + 1 :]
    if before[-1:] and before[-1] in _CHIEFS:
        return Role("chief", frozenset(before[:-1]), tuple(map(_area, _CHIEFS[before[-1]]))), words
    if "chief" in before:
        at = before.index("chief")
        area = [word for word in before[at + 1 :] if word != "officer"]
        ranks = frozenset(before[:at])
        return (Role("ceo", ranks) if area == ["executive"] else Role("chief", ranks, (_area(area or after),))), words
    top = _TOP if before[-2:] == ["vice", "president"] else (*_TOP, ("president",))
    for level in top:
        if tuple(before[-len(level) :]) == level:
            return Role(" ".join(level), frozenset(before[: -len(level)])), words
    for level in _WITH_AREA:
        size = len(level)
        ranks = 0
        while ranks < len(before) - size and before[ranks] in _RANKS and tuple(before[ranks : ranks + size]) != level:
            ranks += 1
        rest = None
        if tuple(before[-size:]) == level:
            rest = before[ranks:-size]
        elif tuple(before[ranks : ranks + size]) == level:
            rest = before[ranks + size :]
        if rest is not None:
            return Role(" ".join(level), frozenset(before[:ranks]), (_area(rest + after),)), words
    return None, words


_TAKES_AREA = {" ".join(level) for level in _WITH_AREA}


def read_title(title: str) -> set[Role]:
    """Each job in a title, as a level and a department: "Founder & Head of Sales" is two."""
    text = re.sub(r"\bchief ([\w ]+?) (?:and|&) ([\w ]+?) officer\b", r"chief \1 officer and chief \2 officer", fold(title))
    parts = _JOIN_RE.split(text)
    roles: list[Role] = []
    waiting: list[str] = []
    for at in range(0, len(parts), 2):
        joined = parts[at - 1].strip() if at else ""
        role, words = _read_role(_CUT_RE.sub("", parts[at]))
        if not words:
            continue
        # A comma can start the department, as in "Head, Clinical Operations", or the employer.
        beside = joined in {"and", "&", "/", "+"}
        if role:
            if waiting and beside and role.level in _TAKES_AREA:  # "Sales & Marketing Director"
                role = Role(role.level, role.ranks, (role.areas[0] | _area(waiting),))
            elif waiting:
                roles.append(Role(" ".join(waiting)))
            waiting = []
            roles.append(role)
        elif roles and roles[-1].level in _TAKES_AREA:
            last = roles[-1]
            if beside or not last.areas[0] or _ONE_AREA_RE.search(parts[at]):
                roles[-1] = Role(last.level, last.ranks, (last.areas[0] | _area(words),))
        elif not roles or beside:
            if waiting:
                roles.append(Role(" ".join(waiting)))
            cut = words.index("of") if "of" in words else len(words)
            waiting = words[:cut]
    if waiting:
        roles.append(Role(" ".join(waiting)))
    return set(roles)


def _same_job(ours: Role, theirs: Role, exact: bool = False) -> bool:
    if (ours.level, ours.ranks) != (theirs.level, theirs.ranks):
        return False
    if exact or ours.level == "chief":
        return bool(set(ours.areas) & set(theirs.areas))
    # "Head of Sales" says less than "Head of Sales & Marketing", and "Director" less than "Sales Director".
    return any(a <= b or b <= a for a in ours.areas for b in theirs.areas)


def _all_in(ours: set[Role], theirs: set[Role], exact: bool = False) -> bool:
    return all(any(_same_job(role, other, exact) for other in theirs) for role in ours)


def titles_equivalent(lead_title: str, research_title: str) -> bool:
    """Whether two titles for the same person agree. One can say less than the other."""
    ours, theirs = read_title(lead_title), read_title(research_title)
    # Whole jobs are compared, so "Deputy CEO" and "Group CEO" still aren't "CEO".
    return not ours or not theirs or _all_in(ours, theirs) or _all_in(theirs, ours)


def _top_jobs(roles: set[Role]) -> set[str]:
    """Managing director or CEO, of the company or its group, when the title holds nothing else."""
    levels = {role.level for role in roles}
    return levels if levels <= {"managing director", "ceo"} and all(role.ranks <= {"group"} for role in roles) else set()


def _one_holder(role: Role) -> bool:
    """A company can have many partners and plain directors, but one Head of Sales."""
    if role.level in {"partner", "principal", "co founder", "owner", "co owner"}:
        return False
    return role.level not in _TAKES_AREA or role.level == "general manager" or bool(role.areas[0])


def titles_confusable(lead_title: str, research_title: str) -> bool:
    """Roles outreach can easily mix up, such as CEO, Group CEO and Managing Director/CEO."""
    ours, theirs = read_title(lead_title), read_title(research_title)
    if not ours or not theirs:
        return False
    if _all_in(ours, theirs, exact=True) and _all_in(theirs, ours, exact=True) and any(map(_one_holder, ours)):
        return True
    # "Managing Director/CEO" clashes with "CEO", but a separate MD and CEO is normal.
    return bool(_top_jobs(ours) & _top_jobs(theirs))


def may_be_a_board_listing(lead_title: str, research_title: str) -> bool:
    """Company registers list whoever runs a company as plain "Director", which doesn't deny their title."""
    boardroom = {"ceo", "managing director", "chief", "president", "chair", "founder", "co founder", "owner", "co owner", "managing partner"}
    return read_title(research_title) == {Role("director")} and any(role.level in boardroom for role in read_title(lead_title))


def title_weight(title: str) -> int:
    """Lower for a title that is often held elsewhere, or before, so it doesn't replace a person's main one."""
    if re.match(r"\s*(?:former|ex)\b", title, re.IGNORECASE):
        return 0
    return 1 if all(role.level in {"director", "partner", "principal", "owner", "co owner", "vice president"} for role in read_title(title)) else 2


def title_length(title: str) -> int:
    return len(_words(fold(title)))
