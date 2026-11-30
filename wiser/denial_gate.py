"""Routes 835 remittance lines to WISeR work queues.

Pass `route_remittance` to Ledger(denial_router=...). The ledger uses it in two places:
  receive()   validates the lines of an incoming 835, and refuses unknown fields
  explain()   classifies the lines of every 835 linked to a delivery

A line uses the LineAdjudication fields from denial.py: hcpcs, group_code, carc, rarc,
msn, place_of_service, in_scope, furnished, abn_on_file, ga_modifier.
"""
from __future__ import annotations

from dataclasses import fields

from denial import LineAdjudication, classify_line

FIELD_NAMES = frozenset(f.name for f in fields(LineAdjudication))


def route_remittance(lines: list[dict]) -> list[dict]:
    routed = []
    for raw in lines:
        unknown = set(raw) - FIELD_NAMES
        if unknown:
            raise ValueError(f"Unknown remittance fields: {sorted(unknown)}")
        if not raw.get("hcpcs"):
            raise ValueError("Each remittance line needs an hcpcs code")
        result = classify_line(LineAdjudication(**raw))
        routed.append({
            "hcpcs": result.hcpcs,
            "queue": result.queue.value,
            "reason": result.reason,
            "remedy": result.remedy,
            "flags": list(result.flags),
        })
    return routed
