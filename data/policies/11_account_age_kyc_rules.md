# Account Age, KYC Tier & Trust Baseline

## [POL-KYC-01] Trusted Established Account Fast-Pass
Accounts with `account_age_days >= 180` AND `kyc_tier` in (`verified`, `enhanced`) AND zero shared-device anomalies, zero prior disputes in the 2-hop subgraph, and normal merchant risk (`low`/`medium`, dispute ratio < 0.9%) should be set to `APPROVE` to minimize false-positive customer friction.

## [POL-KYC-02] New & Unverified Account Step-Up Policy
Accounts with `account_age_days < 14` or `kyc_tier == 'unverified'` lack behavioral history:
- Clean transaction on low-risk merchant, normal amount, no graph anomalies: `APPROVE` (or `STEP_UP_AUTH` if amount > \$500).
- Combined with proxy/VPN IP, high-risk merchant, or shared IP/device: `STEP_UP_AUTH` (escalate to `BLOCK` if prior dispute linkage exists).
