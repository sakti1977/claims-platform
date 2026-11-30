"""X12 envelopes and 999 acknowledgments for the synthetic subset.

Covers:
- ISA/IEA interchange and GS/GE functional group envelopes, with the control-number
  and count checks that X12 requires.
- ST/SE transaction framing, with SE01 (segment count) and SE02 (control number) checks.
- Rejection of reserved separators inside values, and of over-long ISA fields.
- Building and parsing 999 functional acknowledgments, and passing them to
  Ledger.receive so they link to the delivery they acknowledge.

Not covered: the 5010 implementation guides and payer companion guides, 277CA and 835
parsing, and syntax validation by an X12 editor. A production file must still go through
a licensed translator before it leaves the building.
"""
ELEMENT = "*"
SUB_ELEMENT = ":"
SEGMENT_END = "~"
REPETITION = "^"
VERSION = "00501"
ISA_WIDTHS = (2, 10, 2, 10, 2, 15, 2, 15, 6, 4, 1, 5, 9, 1, 1, 1)
STATUS_BY_CODE = {
    "A": "accepted",
    "E": "accepted",  # accepted with errors
    "R": "rejected",
    "M": "rejected",
    "W": "rejected",
    "X": "rejected",
}


def _value(text):
    text = str(text)
    for reserved in (ELEMENT, SUB_ELEMENT, SEGMENT_END, REPETITION):
        if reserved in text:
            raise ValueError(f"Value contains reserved separator {reserved!r}: {text!r}")
    return text


def _isa(sender, receiver, when, control, usage):
    if usage not in ("T", "P"):
        raise ValueError("usage must be T (test) or P (production)")
    fields = [
        "00", "", "00", "", "ZZ", _value(sender), "ZZ", _value(receiver),
        when.strftime("%y%m%d"), when.strftime("%H%M"), REPETITION, VERSION,
        f"{control:09d}", "0", usage, SUB_ELEMENT,
    ]
    padded = []
    for value, width in zip(fields, ISA_WIDTHS):
        if len(value) > width:
            raise ValueError(f"ISA value {value!r} is longer than {width} characters")
        padded.append(value.ljust(width))
    return ELEMENT.join(["ISA", *padded]) + SEGMENT_END


def _segments(text):
    if not text.endswith(SEGMENT_END):
        raise ValueError("Missing segment terminator at end of text")
    return [segment.split(ELEMENT) for segment in text[:-1].split(SEGMENT_END)]


def _check_transaction(segs):
    """Check one transaction: it starts with ST, ends with SE, SE01 counts its segments, SE02 matches ST02."""
    if segs[0][0] != "ST" or segs[-1][0] != "SE":
        raise ValueError("Transaction must start with ST and end with SE")
    if int(segs[-1][1]) != len(segs):
        raise ValueError(f"SE01 says {segs[-1][1]} segments; found {len(segs)}")
    if segs[-1][2] != segs[0][2]:
        raise ValueError("SE02 does not match ST02")
    return segs


def envelope(transactions, *, sender, receiver, when, control, functional_id="HC",
             guide="005010X222A1", usage="T"):
    """Wrap transactions (each ST...SE with its terminator) in ISA/GS/GE/IEA.

    The interchange control number is used for ISA13 and IEA02, and as the group control
    number in GS06 and GE02. Each transaction is checked before it is wrapped.
    """
    if not transactions:
        raise ValueError("No transactions to wrap")
    for tx in transactions:
        _check_transaction(_segments(tx))
    isa = _isa(sender, receiver, when, control, usage)
    gs = ELEMENT.join([
        "GS", functional_id, _value(sender), _value(receiver),
        when.strftime("%Y%m%d"), when.strftime("%H%M"), str(control), "X", guide,
    ]) + SEGMENT_END
    ge = f"GE{ELEMENT}{len(transactions)}{ELEMENT}{control}{SEGMENT_END}"
    iea = f"IEA{ELEMENT}1{ELEMENT}{control:09d}{SEGMENT_END}"
    return isa + gs + "".join(transactions) + ge + iea


def parse_envelope(text):
    """Parse one interchange with one functional group. Checks every count and control number."""
    segs = _segments(text)
    if segs[0][0] != "ISA" or segs[-1][0] != "IEA":
        raise ValueError("Interchange must start with ISA and end with IEA")
    isa, iea = segs[0], segs[-1]
    if len(isa) != 17:
        raise ValueError("ISA must have 16 elements")
    control = int(isa[13])
    if iea[1] != "1" or int(iea[2]) != control:
        raise ValueError("IEA01 or IEA02 does not match the interchange")
    body = segs[1:-1]
    if body[0][0] != "GS" or body[-1][0] != "GE":
        raise ValueError("Expected exactly one functional group")
    gs, ge = body[0], body[-1]
    if ge[2] != gs[6]:
        raise ValueError("GE02 does not match GS06")
    transactions, current = [], None
    for seg in body[1:-1]:
        if seg[0] == "ST":
            if current is not None:
                raise ValueError("ST found before the previous SE")
            current = [seg]
        elif current is None:
            raise ValueError(f"Segment {seg[0]} is outside a transaction")
        else:
            current.append(seg)
            if seg[0] == "SE":
                transactions.append(_check_transaction(current))
                current = None
    if current is not None:
        raise ValueError("Transaction has no SE")
    if int(ge[1]) != len(transactions):
        raise ValueError("GE01 does not match the number of transactions")
    return {
        "sender": isa[6].strip(),
        "control": control,
        "group_control": gs[6],
        "transactions": transactions,
    }


def build_999(*, sender, receiver, when, control, st02, acknowledged_st02, code):
    """Build a 999 interchange acknowledging one transaction (ST02 = acknowledged_st02)."""
    if code not in STATUS_BY_CODE:
        raise ValueError(f"Unknown AK5 code {code!r}")
    accepted = STATUS_BY_CODE[code] == "accepted"
    ak9 = code if code in ("A", "E") else "R"
    segments = [
        f"ST{ELEMENT}999{ELEMENT}{st02}{ELEMENT}005010X231A1",
        f"AK1{ELEMENT}HC{ELEMENT}{control}{ELEMENT}005010X222A1",
        f"AK2{ELEMENT}837{ELEMENT}{acknowledged_st02}{ELEMENT}005010X222A1",
        f"AK5{ELEMENT}{code}",
        f"AK9{ELEMENT}{ak9}{ELEMENT}1{ELEMENT}1{ELEMENT}{1 if accepted else 0}",
    ]
    tx = SEGMENT_END.join([*segments, f"SE{ELEMENT}{len(segments) + 1}{ELEMENT}{st02}"]) + SEGMENT_END
    return envelope([tx], sender=sender, receiver=receiver, when=when, control=control,
                    functional_id="FA", guide="005010X231A1")


def parse_999(segs):
    """Read one 999 transaction (a list of segments) into its acknowledged ST02 and status."""
    if segs[0][0] != "ST" or segs[0][1] != "999":
        raise ValueError("Not a 999 transaction")
    ak2 = [s for s in segs if s[0] == "AK2"]
    ak5 = [s for s in segs if s[0] == "AK5"]
    ak9 = [s for s in segs if s[0] == "AK9"]
    if len(ak2) != 1 or len(ak5) != 1 or len(ak9) != 1:
        raise ValueError("999 must contain one AK2, one AK5 and one AK9")
    code = ak5[0][1]
    if code not in STATUS_BY_CODE:
        raise ValueError(f"Unknown AK5 code {code!r}")
    return {
        "st02": segs[0][2],
        "acknowledged_st02": ak2[0][2],
        "code": code,
        "status": STATUS_BY_CODE[code],
    }


def receive_999(ledger, text, *, sender, payer):
    """Parse a 999 interchange and hand each acknowledgment to the ledger.

    sender and payer come from the connection the file arrived on. Returns one entry per
    acknowledgment: the matched delivery ID, or None when no delivery matches.
    """
    parsed = parse_envelope(text)
    matches = []
    for segs in parsed["transactions"]:
        if segs[0][1] != "999":
            raise ValueError("Only 999 transactions are accepted here")
        summary = parse_999(segs)
        matches.append(ledger.receive({
            "sender": sender,
            "id": f"{parsed['control']}-{summary['st02']}",
            "kind": "999",
            "payer": payer,
            "reference": int(summary["acknowledged_st02"]),
            "status": summary["status"],
        }))
    return matches
