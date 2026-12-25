# Graph Escalation Rule: Shared Device Fraud Rings

## [POL-RNG-01] Multi-Account Shared Device Ring
Legitimate households rarely share a single browser/device fingerprint across 4 or more distinct user accounts transacting at the same merchant within 24 hours.
- **Escalation rule:**
  - **>= 3 distinct users** sharing the same `device_id` within 72 hours AND **any linked user has a prior dispute** OR all target the same merchant within 24 hours -> `BLOCK`.
  - **>= 2 distinct users** sharing the same `device_id` within 72 hours with **no prior disputes** -> `STEP_UP_AUTH`.
- **Citation requirement:** Adjudicators invoking `[POL-RNG-01]` must cite at least one `USED_DEVICE` or `ON_DEVICE` edge proving the shared device link.

## [POL-RNG-02] Synthetic Identity Device Farm
Multiple unverified or newly created accounts (account age < 30 days) cycling through 1–2 device fingerprints to redeem promotional credits or launder stolen cards.
- **Required action:** Immediate `BLOCK` when unique users per device >= 4 and average account age is under 30 days.
