# Merchant Risk Tiers & Dispute Ratio Thresholds

## [POL-MRC-01] Rolling 30-Day Chargeback Ratio Monitoring Program
Card networks enforce strict dispute-rate thresholds on acquiring merchants:
- **Standard tier (`< 0.5%` dispute ratio):** Normal processing (`APPROVE` unless user/graph signals indicate fraud).
- **Early warning (`0.5% – 0.9%` dispute ratio):** Monitor closely; apply `STEP_UP_AUTH` for unverified accounts or proxy/VPN traffic.
- **Excessive dispute program (`> 0.9%` dispute ratio):** Elevated risk; trigger `STEP_UP_AUTH` on high-ticket or newly created accounts, and `BLOCK` whenever linked to shared devices, mule clusters, or prior disputes.
- **Critical threshold (`>= 2.0%` dispute ratio):** High probability of compromised/shell merchant. Escalate any suspicious graph link directly to `BLOCK`.

## [POL-MRC-02] Newly Onboarded Merchant Grace Controls
Merchants onboarded within the past 60 days lack established chargeback history and require stricter scrutiny when paired with shared devices, VPNs, or velocity bursts.
