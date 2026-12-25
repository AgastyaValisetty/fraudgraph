# Network Anomalies: Proxy, VPN & Country Mismatch

## [POL-NET-01] Anonymizing Proxy / VPN Usage
Transactions originating from known proxy, VPN, or Tor exit infrastructure (`is_proxy_vpn == true`) mask the true origin of the cardholder.
- **Required action:** VPN alone on an aged, verified account with zero graph risk may receive `STEP_UP_AUTH`. VPN combined with card issuer country mismatch, new account, or linked dispute escalates to `BLOCK`.

## [POL-NET-02] Cross-Border BIN vs. IP Country Mismatch
When the card's issuing country (`cards.country`) differs from the transaction IP's geolocation (`ip_addresses.country`), verify whether the account has established travel or cross-border history.
- **Action rule:** Isolated mismatch on a trusted verified account -> `STEP_UP_AUTH` (never auto-`BLOCK` solely on country mismatch). Mismatch + proxy/VPN or shared device ring -> `BLOCK`.
