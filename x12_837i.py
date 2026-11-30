"""837I institutional claim builder (005010X223A2), for one subscriber-patient.

build_837i() turns a structured hospital or outpatient facility claim into one ST..SE
transaction. Wrap it with x12.envelope(guide="005010X223A2") to get a full interchange;
ledger_institutional_formatter does that for Ledger(formatter=...).

Covers: billing provider with taxonomy, subscriber (patient is the subscriber), one payer,
statement period, institutional claim code (CL1: admission type, source and patient status),
type of bill (inpatient 11, outpatient 13, swing bed 18), principal and other diagnoses,
an optional MS-DRG, revenue-coded service lines (SV2), claim frequency (original, replacement
or void) and the payer claim number (REF*F8) that replacements and voids must name.

Not covered: attending, operating and referring providers, admitting diagnosis and admission
date, condition, occurrence and value codes, procedure codes (ICD-10-PCS), dependent
patients, coordination of benefits, attachments.

The segment layout follows the 005010X223A2 structure. It has not been validated against
the licensed implementation guide or a payer companion guide. Run output through a licensed
translator before it reaches a payer.

Expected claim shape (plain text; reserved separators are rejected). It shares the
professional claim's fields, with these additions and differences:

    {
      ...the 837P fields (patient_control, submitter, receiver, payer_identity, billing,
         subscriber, claim_filing, diagnoses), plus billing["taxonomy"] (ten characters,
         PRV in 2000A). place_of_service is not used on an institutional claim...,
      "bill_type": "11",                         # inpatient; "13" outpatient; "18" swing bed
      "statement_from": "YYYY-MM-DD", "statement_to": "YYYY-MM-DD",   # DTP*434
      "admission_type": "1", "admission_source": "1", "patient_status": "01",   # CL1
      "drg": "470",                              # optional MS-DRG, inpatient
      "diagnoses": ["I50.9", "E11.9"],           # first one is principal
      "lines": [{"revenue_code": "0450", "code": "99285", "units": 1, "cents": 150000,
                 "service_date": "YYYY-MM-DD"}], # code is optional
    }
"""
import re

from claims import CLAIM_FREQUENCY
from x12 import ELEMENT, SEGMENT_END, SUB_ELEMENT, envelope, safe
from x12_837p import (
    MAX_LINES, PROCEDURE_PATTERN, _address, _date, _need, _diagnoses,
    _dollars, _el, _submitted_at, npi_valid,
)

BILL_TYPES = frozenset({"11", "13", "18"})
TAXONOMY_PATTERN = re.compile(r"^[0-9A-Z]{10}$")
REVENUE_PATTERN = re.compile(r"^\d{4}$")
DRG_PATTERN = re.compile(r"^\d{3}$")


def build_837i(claim, *, control, when, kind="original", payer_claim_number=None):
    """Build one 837I transaction (ST..SE, each segment terminated with ~).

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
    taxonomy = str(_need(billing, "taxonomy", "billing"))
    if not TAXONOMY_PATTERN.match(taxonomy):
        raise ValueError("billing.taxonomy must be ten characters, letters and digits")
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

    bill_type = str(_need(claim, "bill_type", "claim"))
    if bill_type not in BILL_TYPES:
        raise ValueError(f"bill_type must be one of {sorted(BILL_TYPES)}")

    stmt_from = _date(_need(claim, "statement_from", "claim"), "statement_from")
    stmt_to = _date(_need(claim, "statement_to", "claim"), "statement_to")
    if stmt_from > stmt_to:
        raise ValueError("statement_from is after statement_to")

    admission_type = str(_need(claim, "admission_type", "claim"))
    if not re.fullmatch(r"[1-9]", admission_type):
        raise ValueError("admission_type must be one digit, 1 to 9")
    admission_source = str(_need(claim, "admission_source", "claim"))
    if not re.fullmatch(r"[A-Z0-9]", admission_source):
        raise ValueError("admission_source must be one letter or digit")
    patient_status = str(_need(claim, "patient_status", "claim"))
    if not re.fullmatch(r"\d{2}", patient_status):
        raise ValueError("patient_status must be two digits")

    drg = claim.get("drg")
    if drg is not None and not DRG_PATTERN.match(str(drg)):
        raise ValueError("drg must be three digits")

    diagnoses = _diagnoses(claim.get("diagnoses"))

    lines = claim.get("lines")
    if not lines or len(lines) > MAX_LINES:
        raise ValueError(f"Need 1 to {MAX_LINES} service lines")
    total_cents = 0
    line_facts = []
    for number, line in enumerate(lines, 1):
        where = f"lines[{number}]"
        revenue = str(_need(line, "revenue_code", where))
        if not REVENUE_PATTERN.match(revenue):
            raise ValueError(f"{where}.revenue_code must be four digits")
        code = line.get("code")
        if code is not None:
            code = str(code).upper()
            if not PROCEDURE_PATTERN.match(code):
                raise ValueError(f"{where}.code must be a five-character procedure code")
        units = _need(line, "units", where)
        if not isinstance(units, int) or isinstance(units, bool) or units < 1:
            raise ValueError(f"{where}.units must be a positive whole number")
        cents = _need(line, "cents", where)
        total_cents += cents
        service_date = _date(_need(line, "service_date", where), f"{where}.service_date")
        line_facts.append((number, revenue, code, _dollars(cents, f"{where}.cents"), units, service_date))

    segments = [
        _el("ST", "837", control, "005010X223A2"),
        _el("BHT", "0019", "00", control, when.strftime("%Y%m%d"), when.strftime("%H%M"), "CH"),
        # 1000A submitter and 1000B receiver
        _el("NM1", "41", "2", _need(submitter, "name", "submitter"), "", "", "", "", "46",
            _need(submitter, "id", "submitter")),
        _el("PER", "IC", _need(contact, "name", "billing.contact"), "TE", phone),
        _el("NM1", "40", "2", _need(receiver, "name", "receiver"), "", "", "", "", "46",
            _need(receiver, "id", "receiver")),
        # 2000A billing provider, with its taxonomy
        _el("HL", "1", "", "20", "1"),
        _el("PRV", "BI", "PXC", taxonomy),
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
        # 2300 claim: CLM05 is type of bill (two digits), qualifier A, then frequency
        f"CLM{ELEMENT}{safe(patient_control)}{ELEMENT}{_dollars(total_cents, 'total')}"
        f"{ELEMENT}{ELEMENT}{ELEMENT}{bill_type}{SUB_ELEMENT}A{SUB_ELEMENT}{CLAIM_FREQUENCY[kind]}"
        f"{ELEMENT}Y{ELEMENT}A{ELEMENT}Y{ELEMENT}Y",
    ]
    if payer_claim_number:
        segments.append(_el("REF", "F8", payer_claim_number))
    segments += [
        _el("DTP", "434", "RD8", f"{stmt_from}-{stmt_to}"),
        _el("CL1", admission_type, admission_source, patient_status),
    ]
    segments.append(ELEMENT.join(["HI", f"ABK{SUB_ELEMENT}{diagnoses[0]}",
                                  *[f"ABF{SUB_ELEMENT}{code}" for code in diagnoses[1:]]]))
    if drg:
        segments.append(ELEMENT.join(["HI", f"DR{SUB_ELEMENT}{drg}"]))

    # 2400 revenue lines: one SV2 per LX
    for number, revenue, code, dollars, units, service_date in line_facts:
        procedure = f"HC{SUB_ELEMENT}{code}" if code else ""
        segments += [
            _el("LX", str(number)),
            ELEMENT.join(["SV2", revenue, procedure, dollars, "UN", str(units)]),
            _el("DTP", "472", "D8", service_date),
        ]

    segments.append(_el("SE", str(len(segments) + 1), control))
    return SEGMENT_END.join(segments) + SEGMENT_END


def validate_claim_837i(claim):
    """Check an 837I claim at intake, before it is stored. Raises ValueError."""
    build_837i(claim, control="0001", when=_submitted_at(claim), kind="original")


def ledger_institutional_formatter(delivery_id, claim, *, kind="original", replaces=None):
    """Adapter for Ledger(formatter=...): one dispatched delivery becomes one 837I interchange.

    Same contract as x12_837p.ledger_formatter: submitted_at fixes the envelope date and
    time, and replaces is the payer claim control number for a replacement or void.
    """
    if not 0 < delivery_id < 10000:
        raise ValueError("delivery IDs must be 1 to 9999 to fit the four-digit control number")
    when = _submitted_at(claim)
    transaction = build_837i(claim, control=f"{delivery_id:04d}", when=when, kind=kind,
                             payer_claim_number=replaces)
    return envelope([transaction], sender=claim["submitter"]["id"], receiver=claim["receiver"]["id"],
                    when=when, control=delivery_id, guide="005010X223A2")


# Ledger reads this attribute at intake, so claims are checked before they are stored.
ledger_institutional_formatter.validate = validate_claim_837i
