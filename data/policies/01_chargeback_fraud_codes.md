# Chargeback Reason Codes: Fraud & Unauthorized Transactions

## [POL-FRD-01] Card-Not-Present Unauthorized Fraud (Reason Code 10.4 / 4837)
Applies when a cardholder reports an online, mobile, or mail-order transaction they did not authorize and the card was not physically present.
- **Required action:** If the transaction shares device fingerprint, IP subnet, or account linkage with any prior open or lost `10.4` / `4837` dispute within 90 days, escalate directly to `BLOCK`.
- **Step-up condition:** A single first-time unauthorized dispute flag on an isolated account without linked entities requires `STEP_UP_AUTH` (3DS2 or biometric challenge) before clearing subsequent orders.

## [POL-FRD-02] Counterfeit & Skimmed Card Fraud (Reason Code 10.3 / 4834)
Covers transactions executed with cloned or compromised card credentials, typically originating from mismatched BIN issuer countries and transaction IP countries.
- **Required action:** `BLOCK` when a card from an issuer country mismatch also exhibits proxy/VPN routing or multiple declined authorizations within 24 hours.

## [POL-FRD-03] Repeated Fraud Disputes on Same Card
When a single `card_id` accumulates 2 or more open/lost fraud disputes within a rolling 60-day window, the card is considered compromised.
- **Required action:** Immediate `BLOCK` on all new authorizations using the compromised card and link-flag all associated user accounts for graph review.

## [POL-FRD-04] Prior Dispute Exposure in Entity Neighborhood
Any transaction whose 2-hop entity neighborhood (user, card, device, IP subnet, or merchant) contains prior fraud disputes (`10.4`, `4837`, `10.3`) represents elevated network contagion risk.
- **Action rule:**
  - If prior disputes in subgraph >= 2 AND linked via shared device or IP subnet: `BLOCK`.
  - If prior disputes in subgraph == 1 on an indirect merchant or IP link only: `STEP_UP_AUTH`.
