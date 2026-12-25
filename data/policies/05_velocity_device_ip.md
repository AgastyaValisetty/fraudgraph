# Velocity & Threshold Policy: Device & IP Limits

## [POL-VEL-03] Failed Attempt Threshold per Device or IP
A single device fingerprint or IP subnet generating excessive failed/flagged transactions indicates scripted checkout abuse or credential stuffing.
- **Threshold:**
  - >= 3 failed/flagged transactions per device in 24 hours -> `STEP_UP_AUTH`.
  - >= 5 failed/flagged transactions per device or IP subnet in 24 hours -> `BLOCK`.

## [POL-VEL-04] Merchant Short-Window Velocity Surge
A sudden surge in transaction volume or unique cards at a merchant within 24 hours relative to its risk tier may reflect a coordinated carding attack or cash-out burst.
- **Threshold:** >= 15 unique cards in 24 hours with a failed/flagged rate >= 15% on a `high` or `critical` risk merchant triggers `BLOCK`; moderate surge (>= 10 unique cards, >= 8% flagged rate) triggers `STEP_UP_AUTH`.
