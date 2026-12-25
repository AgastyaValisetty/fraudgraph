# Chargeback Reason Codes: Processing Errors & Consumer Disputes

## [POL-DSP-01] Duplicate Processing & Incorrect Amount (Reason Code 12.6 / 4834)
Covers duplicate charges for the same goods or services or billing amount discrepancies.
- **Triage guidance:** Duplicate processing without shared device rings or unusual IP velocity should normally be `APPROVE` with an idempotency check alert rather than blocking the customer.

## [POL-DSP-02] Merchandise Not Received / Not as Described (Reason Code 13.1 / 4855)
Consumer disputes claiming non-delivery or material defects. While not always first-party fraud, a high concentration at one merchant signals either a shell merchant or fulfillment collapse.
- **Required action:** If a merchant's rolling 30-day dispute ratio exceeds 0.9%, flag all incoming transactions at that merchant for `STEP_UP_AUTH`, escalating to `BLOCK` when combined with mule-account links or elevated card velocity.
