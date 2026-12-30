"""Decides which Medicare contract a claim belongs to, and holds a claim it cannot place.

Pass `medicare_check` to Ledger(checks=[...]). It runs in stage() and dry_run_scrub(). A claim
whose `payer` starts with "MEDICARE" is held when the claim does not carry enough evidence to
pick a contract, or when it is addressed to a different contract. Other payers are ignored.
Use `route(claim)` before intake to choose the payer key.

Contracts, not companies, are the destination: CGS holds J15, DME-B and DME-C, which are three
different places to send a claim.

What decides the contract (Medicare Claims Processing Manual, chapter 1, sections 10.1.1 and
10.1.5.1, and the CMS EDI Support page):

  institutional (type "I")        billing.address.state, where the institution operates
  professional (type "P")         state, the two-letter state where the service was furnished
  equipment (type "P", by code)   subscriber.address.state, the patient's PERMANENT address:
                                  where they live more than six months of the year. A delivery
                                  address does not count and is not read.

Service codes decide between professional and equipment, never place of service: a doctor's home
visit and a delivered wheelchair can both be place of service 12. The code list is the CMS
DMEPOS Jurisdiction List. A code that is not on it belongs to the regional contractor. Some
listed codes are conditional ("Part B MAC if incident to a physician's service. If other, DME
MAC"). Those need a person's decision on the line: "jurisdiction": "part_b" or "dme".

Two helpers go further than checking the claim against itself:

  readdress(claim)       before intake: when an equipment claim names the wrong equipment region,
                         corrects the payer and keeps the old one in "readdressed_from". Medicare
                         reroutes these electronic claims itself (section 10.1.9), so a hold would
                         only add delay. Any other mismatch is left for medicare_check to hold.
  address_check(lookup)  a second ledger check: holds an equipment claim whose patient state
                         differs from the state on record. A claim that is consistent but wrong
                         passes every other check here.

Not covered: home health and hospice, railroad retirement and mine worker beneficiaries,
institutional providers assigned to a contract outside their state, and the state exceptions
for services outside the physician fee schedule. `door_for` says which front end a payer is
reached through; the ledger keeps the enrollment for each door.
"""
import csv
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

PAYER_PREFIX = "MEDICARE"
DATA = Path(__file__).resolve().parent / "data"

# (first service date covered, file). CMS reissues the list during the year. Add the new file
# here. A claim uses the newest list that starts on or before its service date.
CODE_LISTS = (
    (date(2026, 10, 1), "dmepos_jurisdiction_2026_10.csv"),
)

# Contract -> (company, states). CMS "Who are the MACs" pages, last modified July and August
# 2026, read 2026-12-30.
AB_CONTRACTS = {
    "J5": ("WPS", "IA KS MO NE"),
    "J6": ("NGS", "IL MN WI"),
    "J8": ("WPS", "IN MI"),
    "J15": ("CGS", "KY OH"),
    "JE": ("Noridian", "AS CA GU HI MP NV"),
    "JF": ("Noridian", "AK AZ ID MT ND OR SD UT WA WY"),
    "JH": ("Novitas", "AR CO LA MS NM OK TX"),
    "JJ": ("Palmetto GBA", "AL GA TN"),
    "JK": ("NGS", "CT MA ME NH NY RI VT"),
    "JL": ("Novitas", "DC DE MD NJ PA"),
    "JM": ("Palmetto GBA", "NC SC VA WV"),
    "JN": ("First Coast", "FL PR VI"),
}
DME_CONTRACTS = {
    "DME-A": ("Noridian", "CT DC DE MA MD ME NH NJ NY PA RI VT"),
    "DME-B": ("CGS", "IL IN KY MI MN OH WI"),
    "DME-C": ("CGS", "AL AR CO FL GA LA MS NC NM OK PR SC TN TX VA VI WV"),
    "DME-D": ("Noridian", "AK AS AZ CA GU HI IA ID KS MO MP MT ND NE NV OR SD UT WA WY"),
}
# For Part B, Arlington and Fairfax counties and the City of Alexandria belong to JL, and the
# rest of Virginia to JM, so the state alone is not enough.
SPLIT_PART_B_STATES = {"VA": "JL or JM, depending on the county"}

# Every equipment region is reached through one shared front end. Each regional contractor has
# its own. Manual chapter 24, section 50.4.
EQUIPMENT_DOOR = f"{PAYER_PREFIX}-CEDI"

DECISIONS = {"part_b": "regional", "dme": "equipment"}
LISTED_CODE = re.compile(r"([A-Z])(\d{4})(?:\s*-\s*[A-Z]?(\d{4}))?")


class CannotRoute(ValueError):
    """The claim does not carry enough evidence to pick one contract."""


@dataclass(frozen=True)
class Route:
    contract: str
    company: str
    reason: str

    @property
    def payer(self):
        return f"{PAYER_PREFIX}-{self.contract}"


def _classify(text):
    text = " ".join(text.split())
    if text in ("DME MAC", "DME MAC (not separately payable)"):
        return "equipment"
    if text.startswith("Part B MAC for dates of service on or after 10/01/2010"):
        return "regional"  # every list here starts long after that date
    return "conditional"


@lru_cache(maxsize=None)
def load_code_list(name):
    """Read a CMS jurisdiction list into {code: (kind, CMS wording)}. Ranges are expanded."""
    codes = {}
    with open(DATA / name, encoding="cp1252", newline="") as handle:
        for row in csv.reader(handle):
            if len(row) < 3 or not re.match(r"[A-Z]\d{4}", row[0].strip()):
                continue
            wording = " ".join(row[2].split())
            if not wording:
                raise ValueError(f"{name}: no jurisdiction for {row[0]!r}")
            for letter, first, last in LISTED_CODE.findall(row[0]):
                for number in range(int(first), int(last or first) + 1):
                    code = f"{letter}{number:04d}"
                    entry = (_classify(wording), wording)
                    if codes.setdefault(code, entry)[0] != entry[0]:
                        raise ValueError(f"{name}: {code} is listed twice with different rules")
    return codes


def _codes_for(service_date):
    lists = [(start, name) for start, name in CODE_LISTS if start <= service_date]
    if not lists:
        raise CannotRoute(f"no equipment code list is loaded for service date {service_date}")
    return load_code_list(max(lists)[1])


def _line_kind(line, claim):
    code = line.get("code")
    if not code:
        raise CannotRoute("a professional line has no service code")
    when = date.fromisoformat(line.get("service_date") or claim["service_date"])
    kind, wording = _codes_for(when).get(code, ("regional", ""))
    if kind != "conditional":
        return kind
    decision = line.get("jurisdiction")
    if decision not in DECISIONS:
        raise CannotRoute(
            f"{code} is conditional; set the line's jurisdiction to part_b or dme. CMS: {wording}"
        )
    return DECISIONS[decision]


def _contract(table, state, missing, reason):
    if not state:
        raise CannotRoute(missing)
    for contract, (company, states) in table.items():
        if state in states.split():
            return Route(contract, company, f"{reason} {state}")
    raise CannotRoute(f"{state!r} is not a state or territory with a Medicare contract")


def _state(claim, party):
    return ((claim.get(party) or {}).get("address") or {}).get("state")


def route(claim):
    """Return the Route for a Medicare claim, or raise CannotRoute with what is missing."""
    if claim["type"] == "I":
        return _contract(AB_CONTRACTS, _state(claim, "billing"),
                         "the institution's address is missing", "institution operates in")
    kinds = {_line_kind(line, claim) for line in claim["lines"]}
    if not kinds:
        raise CannotRoute("the claim has no service lines")
    if len(kinds) > 1:
        raise CannotRoute("equipment and other services are on one claim; split it in two")
    if kinds == {"equipment"}:
        return _contract(DME_CONTRACTS, _state(claim, "subscriber"),
                         "the patient's permanent address is missing",
                         "equipment, and the patient lives in")
    state = claim.get("state")
    if state in SPLIT_PART_B_STATES:
        raise CannotRoute(f"{state} is split between {SPLIT_PART_B_STATES[state]}")
    return _contract(AB_CONTRACTS, state, "the state where the service was furnished is missing",
                     "service furnished in")


def medicare_check(claim):
    """Ledger findings for a Medicare claim. An empty list means it is addressed correctly."""
    if not claim["payer"].startswith(PAYER_PREFIX):
        return []
    try:
        target = route(claim)
    except CannotRoute as problem:
        return [f"Medicare routing: {problem}"]
    if claim["payer"] != target.payer:
        return [f"Medicare routing: addressed to {claim['payer']}, belongs to {target.payer} "
                f"({target.reason})"]
    return []


def door_for(payer):
    """The front end a provider must be enrolled with to send to this payer, or None."""
    if not payer.startswith(PAYER_PREFIX):
        return None
    if payer.removeprefix(f"{PAYER_PREFIX}-") in DME_CONTRACTS:
        return EQUIPMENT_DOOR
    return payer


def readdress(claim):
    """Return the claim, sent to the right equipment region if only the region was wrong."""
    regions = {f"{PAYER_PREFIX}-{contract}" for contract in DME_CONTRACTS}
    if claim["payer"] not in regions:
        return claim
    try:
        target = route(claim)
    except CannotRoute:
        return claim
    if target.payer == claim["payer"] or target.payer not in regions:
        return claim
    return {**claim, "payer": target.payer, "readdressed_from": claim["payer"]}


def address_check(lookup):
    """Build a ledger check that compares the patient's state with an independent record.

    lookup(member_id) returns the two-letter state on record, or None when there is none. The
    record must come from outside the claim, such as registration or Medicare's 271 eligibility
    response. A 271 reader must return None, not MD, when N301 is "Refer to MSG for Subscriber
    address": Medicare fills in Baltimore, MD when it cannot format the real address.

    A patient with no record is not held. A person who has confirmed the claim's address, for
    example after a move, sets subscriber "address_confirmed": True.
    """
    def check(claim):
        if not claim["payer"].startswith(PAYER_PREFIX) or claim["type"] == "I":
            return []
        try:
            if route(claim).contract not in DME_CONTRACTS:
                return []
        except CannotRoute:
            return []  # medicare_check reports it
        subscriber = claim["subscriber"]
        if subscriber.get("address_confirmed") is True:
            return []
        on_claim = _state(claim, "subscriber")
        on_record = lookup(subscriber.get("member_id"))
        if on_record is None or on_record == on_claim:
            return []
        return [f"Medicare routing: the claim says the patient lives in {on_claim}, the record says "
                f"{on_record}; confirm the permanent address"]
    return check
