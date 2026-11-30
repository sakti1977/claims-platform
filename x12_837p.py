"""837P professional claim builder (005010X222A1), for one subscriber-patient.

build_837p() turns a structured claim into one ST..SE transaction. Wrap it with
x12.envelope() to get a full interchange.

Covers: billing provider, subscriber (patient is the subscriber), one payer, up to 12
diagnoses and 50 service lines, claim frequency (original, replacement or void), and the
payer claim number (REF*F8) that replacements and voids must name.

Not covered: a dependent patient (loop 2010CA), rendering or referring providers,
coordination of benefits with other payers, attachments, and institutional (837I) claims.

The loop order follows the 005010X222A1 layout. It has not been validated against the
licensed implementation guide or a payer companion guide. Run output through a licensed
translator before it reaches a payer.

Expected claim shape (all values are plain text; reserved separators are rejected):

    {
      "patient_control": "ACCT1001",             # CLM01, up to 20 characters
      "submitter": {"name": ..., "id": ...},     # 1000A, id is the ETIN
      "receiver": {"name": ..., "id": ...},      # 1000B, the clearinghouse
      "payer_identity": {"name": ..., "id": ...},  # 2010BB; "payer" is the ledger route key
      "billing": {"name": ..., "npi": ..., "tax_id": ...,
                  "address": {"line1", "city", "state", "zip"},
                  "contact": {"name": ..., "phone": ...}},   # 2010AA and 1000A PER
      "subscriber": {"member_id", "first", "last", "dob": "YYYY-MM-DD", "sex": "M|F|U",
                     "address": {...}},          # address optional
      "claim_filing": "CI",                      # SBR09
      "place_of_service": "11",                  # CLM05-1
      "diagnoses": ["E11.9", "I10"],             # first one is principal
      "lines": [{"code": "99213", "units": 1, "cents": 7500,
                 "service_date": "YYYY-MM-DD"}],
    }
"""
import re
from datetime import datetime

from claims import CLAIM_FREQUENCY
from x12 import ELEMENT, SEGMENT_END, SUB_ELEMENT, envelope, safe

MAX_DIAGNOSES = 12
MAX_LINES = 50
ICD_PATTERN = re.compile(r"^[A-Z][0-9][0-9A-Z]{1,5}$")
PROCEDURE_PATTERN = re.compile(r"^[A-Z0-9]{5}$")
ZIP_PATTERN = re.compile(r"^\d{5}(\d{4})?$")


def npi_valid(npi):
    """Check an NPI: 10 digits whose Luhn check digit is valid with the 80840 prefix."""
    if not re.fullmatch(r"\d{10}", npi):
        return False
    total = 0
    for i, ch in enumerate(reversed("80840" + npi)):
        digit = int(ch)
        if i % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _need(mapping, key, where):
    if not isinstance(mapping, dict) or mapping.get(key) in (None, ""):
        raise ValueError(f"Missing {where}.{key}")
    return mapping[key]


def _date(text, field):
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%Y%m%d")
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be YYYY-MM-DD") from None


def _dollars(cents, field):
    if not isinstance(cents, int) or isinstance(cents, bool) or cents < 0:
        raise ValueError(f"{field} must be a non-negative whole number of cents")
    return f"{cents // 100}.{cents % 100:02d}"


def _el(*items):
    return ELEMENT.join(safe(item) for item in items)


def _address(address, where):
    line1 = _need(address, "line1", where)
    city = _need(address, "city", where)
    state = _need(address, "state", where)
    zip_code = _need(address, "zip", where)
    if not re.fullmatch(r"[A-Z]{2}", state):
        raise ValueError(f"{where}.state must be a two-letter code")
    if not ZIP_PATTERN.match(zip_code):
        raise ValueError(f"{where}.zip must be 5 or 9 digits")
    return _el("N3", line1), _el("N4", city, state, zip_code)


def _diagnoses(raw):
    if not raw or len(raw) > MAX_DIAGNOSES:
        raise ValueError(f"Need 1 to {MAX_DIAGNOSES} diagnoses")
    codes = []
    for code in raw:
        normalized = str(code).upper().replace(".", "")
        if not ICD_PATTERN.match(normalized):
            raise ValueError(f"Invalid ICD-10-CM code: {code!r}")
        codes.append(normalized)
    return codes


def build_837p(claim, *, control, when, kind="original", payer_claim_number=None):
    """Build one 837P transaction (ST..SE, each segment terminated with ~).

    control: four-digit transaction control number (ST02 and SE02).
    kind: original, replacement or void. Replacements and voids need payer_claim_number,
    the payer's claim control number from the 277CA or 835, which goes in REF*F8.
    """
    control = str(control)
    if not re.fullmatch(r"\d{4}", control):
        raise ValueError("control must be four digits")
    if kind not in CLAIM_FREQUENCY:
        raise ValueError(f"Unknown claim kind: {kind!r}")
    if kind != "original" and not payer_claim_number:
        raise ValueError(f"A {kind} must name the payer claim number (REF*F8)")

    patient_control = _need(claim, "patient_control", "claim")
    if len(str(patient_control)) > 20:
        raise ValueError("patient_control is longer than 20 characters")
    submitter = _need(claim, "submitter", "claim")
    receiver = _need(claim, "receiver", "claim")
    payer = _need(claim, "payer_identity", "claim")
    billing = _need(claim, "billing", "claim")
    subscriber = _need(claim, "subscriber", "claim")
    contact = _need(billing, "contact", "billing")

    npi = str(_need(billing, "npi", "billing"))
    if not npi_valid(npi):
        raise ValueError("billing.npi fails the NPI check digit")
    tax_id = str(_need(billing, "tax_id", "billing"))
    if not re.fullmatch(r"\d{9}", tax_id):
        raise ValueError("billing.tax_id must be nine digits")
    phone = re.sub(r"\D", "", str(_need(contact, "phone", "billing.contact")))
    if len(phone) != 10:
        raise ValueError("billing.contact.phone must be ten digits")

    sex = _need(subscriber, "sex", "subscriber")
    if sex not in ("M", "F", "U"):
        raise ValueError("subscriber.sex must be M, F or U")
    dob = _date(_need(subscriber, "dob", "subscriber"), "subscriber.dob")
    member_id = _need(subscriber, "member_id", "subscriber")
    claim_filing = claim.get("claim_filing", "CI")
    if not re.fullmatch(r"[A-Z]{2}", claim_filing):
        raise ValueError("claim_filing must be a two-letter code")

    pos = claim.get("place_of_service", "11")
    if not re.fullmatch(r"\d{2}", pos):
        raise ValueError("place_of_service must be two digits")

    diagnoses = _diagnoses(claim.get("diagnoses"))

    lines = claim.get("lines")
    if not lines or len(lines) > MAX_LINES:
        raise ValueError(f"Need 1 to {MAX_LINES} service lines")
    total_cents = 0
    line_facts = []
    for number, line in enumerate(lines, 1):
        code = str(_need(line, "code", f"lines[{number}]")).upper()
        if not PROCEDURE_PATTERN.match(code):
            raise ValueError(f"lines[{number}].code must be a five-character procedure code")
        units = _need(line, "units", f"lines[{number}]")
        if not isinstance(units, int) or isinstance(units, bool) or units < 1:
            raise ValueError(f"lines[{number}].units must be a positive whole number")
        cents = _need(line, "cents", f"lines[{number}]")
        total_cents += cents
        service_date = _date(_need(line, "service_date", f"lines[{number}]"), f"lines[{number}].service_date")
        line_facts.append((number, code, _dollars(cents, f"lines[{number}].cents"), units, service_date))

    # Date and time for BHT are the transaction's creation time.
    segments = [
        _el("ST", "837", control, "005010X222A1"),
        _el("BHT", "0019", "00", control, when.strftime("%Y%m%d"), when.strftime("%H%M"), "CH"),
        # 1000A submitter and 1000B receiver
        _el("NM1", "41", "2", _need(submitter, "name", "submitter"), "", "", "", "", "46",
            _need(submitter, "id", "submitter")),
        _el("PER", "IC", _need(contact, "name", "billing.contact"), "TE", phone),
        _el("NM1", "40", "2", _need(receiver, "name", "receiver"), "", "", "", "", "46",
            _need(receiver, "id", "receiver")),
        # 2000A billing provider
        _el("HL", "1", "", "20", "1"),
        _el("NM1", "85", "2", _need(billing, "name", "billing"), "", "", "", "", "XX", npi),
        *_address(_need(billing, "address", "billing"), "billing.address"),
        _el("REF", "EI", tax_id),
        # 2000B subscriber (the patient is the subscriber)
        _el("HL", "2", "1", "22", "0"),
        _el("SBR", "P", "18", "", "", "", "", "", "", claim_filing),
        _el("NM1", "IL", "1", _need(subscriber, "last", "subscriber"),
            _need(subscriber, "first", "subscriber"), "", "", "", "MI", member_id),
    ]
    if subscriber.get("address"):
        segments.extend(_address(subscriber["address"], "subscriber.address"))
    segments += [
        _el("DMG", "D8", dob, sex),
        # 2010BB payer
        _el("NM1", "PR", "2", _need(payer, "name", "payer"), "", "", "", "", "PI",
            _need(payer, "id", "payer")),
        # 2300 claim
        f"CLM{ELEMENT}{safe(patient_control)}{ELEMENT}{_dollars(total_cents, 'total')}"
        f"{ELEMENT}{ELEMENT}{ELEMENT}{pos}{SUB_ELEMENT}B{SUB_ELEMENT}{CLAIM_FREQUENCY[kind]}"
        f"{ELEMENT}Y{ELEMENT}A{ELEMENT}Y{ELEMENT}Y",
    ]
    if payer_claim_number:
        segments.append(_el("REF", "F8", payer_claim_number))
    segments.append(ELEMENT.join(["HI", f"ABK{SUB_ELEMENT}{diagnoses[0]}",
                                  *[f"ABF{SUB_ELEMENT}{code}" for code in diagnoses[1:]]]))

    # 2400 service lines
    for number, code, dollars, units, service_date in line_facts:
        segments += [
            _el("LX", str(number)),
            ELEMENT.join(["SV1", f"HC{SUB_ELEMENT}{code}", dollars, "UN", str(units), "", "", "1"]),
            _el("DTP", "472", "D8", service_date),
        ]

    segments.append(_el("SE", str(len(segments) + 1), control))
    return SEGMENT_END.join(segments) + SEGMENT_END


def _submitted_at(claim):
    try:
        return datetime.strptime(claim.get("submitted_at"), "%Y-%m-%dT%H:%M")
    except (TypeError, ValueError):
        raise ValueError("submitted_at must be YYYY-MM-DDTHH:MM") from None


def validate_claim(claim):
    """Check an 837P claim at intake, before it is stored. Raises ValueError.

    Runs the same checks as the builder, for an original claim. Replacements and voids also
    need the payer claim number, which is checked at dispatch.
    """
    build_837p(claim, control="0001", when=_submitted_at(claim), kind="original")


def ledger_formatter(delivery_id, claim, *, kind="original", replaces=None):
    """Adapter for Ledger(formatter=...): one dispatched delivery becomes one interchange.

    The claim must carry submitted_at (YYYY-MM-DDTHH:MM). That fixes the envelope date and
    time, so the stored body is the same every time it is built. The clearinghouse
    compares digests of that body on reconcile.

    replaces is the payer's claim control number for a replacement or void (REF*F8). The
    ledger supplies it; the delivery ID is used only as the control number.
    """
    if not 0 < delivery_id < 10000:
        raise ValueError("delivery IDs must be 1 to 9999 to fit the four-digit control number")
    when = _submitted_at(claim)
    transaction = build_837p(claim, control=f"{delivery_id:04d}", when=when, kind=kind,
                             payer_claim_number=replaces)
    return envelope([transaction], sender=claim["submitter"]["id"], receiver=claim["receiver"]["id"],
                    when=when, control=delivery_id)


# Ledger reads this attribute at intake, so claims are checked before they are stored.
ledger_formatter.validate = validate_claim
