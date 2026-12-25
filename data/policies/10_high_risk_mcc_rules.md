# High-Risk Merchant Category Code (MCC) Rules

## [POL-MCC-01] High-Risk Digital Goods & Value-Transfer MCCs
Certain MCCs experience disproportionately high card-not-present fraud and rapid cash-out risk:
- `5734` / `5815` / `5816` / `5817` (Software, Digital Goods, Games)
- `6051` (Crypto / Quasi-Cash / Foreign Currency)
- `4829` (Money Transfers / Wire Services)
- `7995` (Betting / Casino Gaming)
- `5944` (Jewelry / High-Resale Goods)
- **Action rule:** High-risk MCC alone does NOT justify `BLOCK` on clean, aged, verified accounts (`APPROVE`). However, combining a high-risk MCC with shared devices, card-testing velocity, or prior disputes escalates the required action to `BLOCK` (or `STEP_UP_AUTH` for mild anomalies such as VPN-only or new account).
