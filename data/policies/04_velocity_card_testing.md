# Velocity & Threshold Policy: Card Testing & Micro-Transactions

## [POL-VEL-01] Card Testing Velocity Burst
Fraudsters validate stolen card dumps by firing rapid low-value ("micro") transactions (typically under \$15.00 USD) across multiple unrelated merchants.
- **Threshold:** Same `card_id` attempting **>= 4 transactions across >= 3 distinct merchants** within **10 minutes**, or **>= 5 transactions** in a 1-hour burst with amount < \$20.00.
- **Required action:** Immediate `BLOCK`. Card testing almost always precedes high-value cash-out fraud.

## [POL-VEL-02] High-Value First-Time Velocity Spike
A single transaction or short burst exceeding 3x the normal ticket size for a newly created account (account age < 30 days) or unverified KYC tier without prior trusted device history.
- **Required action:** Trigger `STEP_UP_AUTH` for isolated spikes; escalate to `BLOCK` if paired with proxy/VPN IP or prior dispute exposure.
