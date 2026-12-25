# Graph Escalation Rule: 2-Hop Exposure & Degree Centrality

## [POL-RNG-05] Two-Hop Dispute Exposure
Even when the transacting user has zero direct disputes, being within 2 hops of a disputed transaction via a shared card, device, IP subnet, or mule account elevates fraud probability.
- **Action matrix:**
  - Direct (1-hop) dispute on same user/card -> `BLOCK`.
  - 2-hop dispute via shared `device_id` -> `BLOCK`.
  - 2-hop dispute via shared `ip_subnet` at a high-risk merchant -> `BLOCK`.
  - 2-hop dispute via shared `ip_subnet` at a normal merchant -> `STEP_UP_AUTH`.
  - No disputes in 2-hop neighborhood and no velocity anomalies -> `APPROVE`.

## [POL-RNG-06] Abnormal Entity Degree Centrality
Devices or IPs with unusually high node degree (connected to many distinct users/cards relative to normal population) signal emulators, bot farms, or recycled fraud infrastructure.
- **Threshold:** `unique_users_per_device >= 4` triggers automatic `BLOCK` when combined with elevated merchant dispute ratio or recent account creation.
