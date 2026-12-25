# Chargeback Reason Codes: Authorization Errors

## [POL-AUT-01] No Authorization Obtained (Reason Code 11.1 / 4808)
Occurs when a transaction was settled without obtaining a valid issuer authorization approval code.
- **Triage guidance:** Treat isolated authorization errors as operational issues unless accompanied by rapid retry bursts or card-testing behavior.

## [POL-AUT-02] Declined Authorization Retry Abuse (Reason Code 11.3 / 4812)
Repeated retries against the same card after soft or hard declines indicate either account takeover or automated BIN enumeration.
- **Required action:** 3 or more failed/flagged authorizations on the same card in 1 hour triggers `STEP_UP_AUTH`. 5 or more failed attempts across distinct merchants in under 10 minutes triggers `BLOCK`.
