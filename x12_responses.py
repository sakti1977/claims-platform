"""277CA claim acknowledgments and 835 remittances: parsed into ledger events.

receive_responses() reads one interchange, maps each claim in it to the delivery it answers,
and passes the result to Ledger.receive. A claim that matches no delivery is still saved,
as an unmatched response, so it can be reconciled by hand.

277CA (one claim status block per transaction):
  TRN02          patient control number, matched to the delivery's CLM01
  STC01-1        claim status category. A2 is accepted into adjudication. A3, A6, A7 and A8
                 are rejected (CMS and X12 RFI 2203). A0, A1, A4 and A5 are not decisions and
                 are ignored.
  REF*1K         payer claim control number
835 (one or more claims per transaction):
  CLP01          patient control number
  CLP02          claim status (any status means the payer adjudicated the claim)
  CLP03, CLP04   charge and paid amounts
  CLP07          payer claim control number
  SVC/CAS/LQ     service lines with adjustments: hcpcs, group code, first reason code,
                 first remark code. Only adjusted lines are passed to the denial router.

Assumptions to check against a real payer file before relying on them: TRN02 is the patient
control number and REF*1K sits in the same block. A 277CA with more than one claim block
is refused, because this parser does not yet read the HL hierarchy.
"""
from decimal import Decimal

from x12 import parse_envelope

ACCEPTED_277CA = frozenset({"A2"})
REJECTED_277CA = frozenset({"A3", "A6", "A7", "A8"})


def _cents(text):
    if not text:
        return None
    return int((Decimal(text) * 100).to_integral_value())


def parse_277ca(segs):
    """Read one 277 transaction into a claim decision, or None if it is not a decision."""
    if segs[0][0] != "ST" or segs[0][1] != "277":
        raise ValueError("Not a 277 transaction")
    blocks = [s for s in segs if s[0] == "TRN"]
    if len(blocks) != 1:
        raise ValueError("This parser reads one claim status block per 277CA transaction")
    patient_control = blocks[0][2]
    categories = [s[1].split(":")[0] for s in segs if s[0] == "STC"]
    category = categories[0] if categories else None
    numbers = [s[2] for s in segs if s[0] == "REF" and len(s) > 2 and s[1] == "1K"]
    if category in ACCEPTED_277CA:
        status = "accepted"
    elif category in REJECTED_277CA:
        status = "rejected"
    else:
        status = None
    return {
        "patient_control": patient_control,
        "category": category,
        "status": status,
        "payer_claim_number": numbers[0] if numbers else None,
    }


def parse_835(segs):
    """Read one 835 transaction into its claims. Each claim lists its adjusted service lines."""
    if segs[0][0] != "ST" or segs[0][1] != "835":
        raise ValueError("Not an 835 transaction")
    claims, claim, line = [], None, None
    for seg in segs:
        tag = seg[0]
        if tag == "CLP":
            claim = {
                "patient_control": seg[1],
                "claim_status": seg[2] if len(seg) > 2 else None,
                "charge_cents": _cents(seg[3]) if len(seg) > 3 else None,
                "paid_cents": _cents(seg[4]) if len(seg) > 4 else None,
                "payer_claim_number": seg[7] if len(seg) > 7 and seg[7] else None,
                "lines": [],
            }
            claims.append(claim)
            line = None
        elif tag == "SVC" and claim is not None:
            hcpcs = seg[1].split(":")[1] if ":" in seg[1] else seg[1]
            line = {"hcpcs": hcpcs}
            claim["lines"].append(line)
        elif tag == "CAS" and line is not None and "group_code" not in line:
            line["group_code"] = seg[1]
            line["carc"] = seg[2] if len(seg) > 2 else None
        elif tag == "LQ" and line is not None and len(seg) > 2 and seg[1] == "HE" and "rarc" not in line:
            line["rarc"] = seg[2]
    for claim in claims:
        claim["lines"] = [line for line in claim["lines"] if "group_code" in line]
    if not claims:
        raise ValueError("835 transaction has no claim payments")
    return claims


def _delivery_for(ledger, payer, patient_control):
    # The newest delivery for this patient control number that has been sent. A replacement
    # chain shares the patient control number, so the newest one is the one answered.
    row = ledger.db.execute(
        """SELECT delivery.id FROM delivery JOIN claim ON claim.id = delivery.claim
        WHERE delivery.payer=? AND json_extract(claim.body,'$.patient_control')=?
        AND delivery.state IN ('unknown','received') ORDER BY delivery.id DESC LIMIT 1""",
        (payer, patient_control),
    ).fetchone()
    return row[0] if row else None


def receive_responses(ledger, text, *, sender, payer):
    """Parse a 277CA or 835 interchange and pass each claim to the ledger.

    sender and payer come from the connection the file arrived on. Returns one tuple per
    claim: (kind, patient_control, matched delivery ID or None). Undecided 277CA claims are
    omitted.
    """
    parsed = parse_envelope(text)
    outcomes = []
    for index, segs in enumerate(parsed["transactions"]):
        kind = segs[0][1]
        if kind == "277":
            claim = parse_277ca(segs)
            if claim["status"] is None:
                continue
            delivery = _delivery_for(ledger, payer, claim["patient_control"])
            event = {
                "sender": sender, "id": f"{parsed['control']}-{index}", "kind": "277CA",
                "payer": payer, "reference": delivery, "status": claim["status"],
                "patient_control": claim["patient_control"],
            }
            if claim["payer_claim_number"]:
                event["payer_claim_number"] = claim["payer_claim_number"]
            ledger.receive(event)
            outcomes.append(("277CA", claim["patient_control"], delivery))
        elif kind == "835":
            for number, claim in enumerate(parse_835(segs)):
                delivery = _delivery_for(ledger, payer, claim["patient_control"])
                event = {
                    "sender": sender, "id": f"{parsed['control']}-{index}-{number}", "kind": "835",
                    "payer": payer, "reference": delivery, "lines": claim["lines"],
                    "patient_control": claim["patient_control"],
                }
                if claim["payer_claim_number"]:
                    event["payer_claim_number"] = claim["payer_claim_number"]
                ledger.receive(event)
                outcomes.append(("835", claim["patient_control"], delivery))
        else:
            raise ValueError(f"Unsupported transaction in response file: {kind}")
    return outcomes
