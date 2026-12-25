# Graph Escalation Rule: Chargeback Mule Clusters

## [POL-RNG-03] Chargeback Mule Account Linkage
A mule cluster forms when an account with a prior chargeback (Account A) shares an IP subnet or device with another account (Account B) that subsequently transacts at a merchant with elevated dispute rates.
- **Required action:**
  - If the transaction's user shares an `ip_subnet` with a disputed user AND the destination merchant has rolling 30-day dispute ratio >= 0.9% (or `risk_tier` is `high`/`critical`) -> `BLOCK`.
  - If the user shares an `ip_subnet` with a disputed user at a low-risk merchant -> `STEP_UP_AUTH`.
- **Citation requirement:** Cite the connecting `CONNECTED_FROM` or `DISPUTES` edges observed in the subgraph tool output.

## [POL-RNG-04] Coordinated Collusion / Bust-Out Ring
When 2 or more accounts connected via shared IP or device systematically pay the same recently created merchant (merchant age < 60 days) with elevated dispute activity, treat as collusion / shell-merchant cash-out.
- **Required action:** Immediate `BLOCK` and merchant freeze alert.
