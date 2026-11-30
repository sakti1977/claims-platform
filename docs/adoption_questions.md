# Payer adoption questions

Questions to put to each payer before go-live. This repo is a sample, so these are the questions a real client adopting it must answer. Each answer belongs in that payer's configuration, not in the shared code.

## 1. Resubmission after a rejection or denial

The code routes corrections by payer outcome. The payer's answer decides which path applies.

- **After a 277CA rejection** (the claim never entered adjudication), does the payer accept a new original (frequency 1) with no payer claim number? Our code sends a new original. Sources: X12 (RFI 2398; RARC list); X12's RARC N142 says "The original claim was denied. Resubmit a new claim, not a replacement claim." and a rejected claim is usually resubmitted as an original, because the payer never accepted it.
- **After an 835 denial or payment**, does the payer accept a replacement (frequency 7) with the original payer claim control number in REF*F8? Our code sends a replacement only after an 835. Sources: X12 (RFI 2398; RARC list); frequency 7 signifies replacement and requires the original payer claim control number.
- **Does the payer send N142 on denied claims?** If so, a replacement is wrong for that claim, and the classifier should route to a new original. Confirm the exact remark codes the payer uses.
- **Which remark codes does the payer send with CARC 16 (missing or invalid information)?** N380 asks for a corrected claim; N142 asks for a new claim. Confirm the mapping.

## 2. Voids

- Does the payer accept frequency 8 (void) only after adjudication, or also on pending claims? Our code requires an 835 first.
- What is the payer's void window?
- Must a void match the original claim's data elements? Some payers reject a void whose elements differ from the original, and require a void followed by a separate replacement.

## 3. Acknowledgments

- Which acknowledgments does the payer send: 999, 277CA, 835? Which of them carry a payer claim control number?
- Does a 277CA acceptance mean the claim is accepted for processing only, not adjudicated?

## 4. Filing windows

- What is the payer's deadline for resubmitting a corrected claim or a replacement, counted from the 835 date or the service date?

## 5. WISeR and prior authorization (Medicare only)

- Which MAC jurisdiction covers the client's providers?
- Does the MAC or participant publish a UTN format for the client's jurisdiction? See the [CMS verification record](cms_verification.md), where the UTN format is still open.

## Sources

- X12 RFI 2398, replacement claims and RARC N142: https://x12.org/resources/requests-for-interpretation/rfi-2398-replacement-claims-rarc-n142
- X12 remittance advice remark codes (N142): https://x12.org/codes/remittance-advice-remark-codes
- Steady Medical Billing, rejected versus denied claims (2026): https://steadymedicalbilling.com/denied-vs-rejected-claims/
- Adentris, CO-16 denial codes in behavioral health (N380, N142): https://blog.adentris.com/co-16-denial-code-behavioral-health/
