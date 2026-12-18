# DRISHTI Operating Policies & Decision Rules

Every operational policy in DRISHTI is versioned and surfaced via `GET /api/incidents/{incident_id}/policies`. Absent local rules fall back to manual human review rather than invented defaults.

## 1. Evidence Freshness & Synchronization
- **Owner**: Deployment operator (`DRISHTI_MANIFEST_POLL_MS` environment variable)
- **Rules**:
  - Dashboard layer manifest polls every `5,000 ms` as missed-event recovery alongside WebSocket push.
  - A dashboard poll interval does not fetch satellite passes or advance source observation timestamps.
  - Responder GPS fixes older than `30 minutes` (`1800 s`) are marked stale and excluded from nearest-team route selection.

## 2. GIS Coverage & Damage Confirmation (`risk_policies`)
- **Owner**: Authorized incident command (`api/assessment.py`)
- **Rules**:
  - 250 m metric display grid requires `coverage_ratio >= 0.5` (`valid_area_m2 / cell_area_m2`); lower coverage displays `"Unknown"` (gray hatching). Zero new water with adequate coverage is labeled `"No new water detected"` and never `"safe"`.
  - Without an approved `risk_policies` record (`status='active'`), assessment risk rating displays `"Risk rating pending review"`.
  - Intersecting hazard geometry and asset records classify the asset as potentially exposed; only a signed field inspection increments confirmed damaged asset counts.

## 3. Rescue Triage & Non-Discrimination (`triage_sla_policies`)
- **Owner**: Local dispatch authority (`api/triage.py`)
- **Rules**:
  - Self-reported immediate danger triggers an immediate attention alert before any optional text cues run; model labels never suppress urgent alerts.
  - Unassessed queue sort key: `(danger_reported DESC, overdue DESC, waiting_started_at ASC, id ASC)`.
  - Reviewed queue sort key: `(urgency_rank DESC, deadline_missing_safe_rank, waiting_started_at ASC, id ASC)`.
  - Priority sorting never inspects name, language, channel, device type, caste, religion, gender, income, or duplicate-call counts. Missing `verified_headcount` or unknown GPS never suppresses priority.
  - Downgrading a critical/urgent case requires second review by a different authorized officer (`expected_version` enforced).

## 4. Accessible Relief Routing (`api/routing.py`)
- **Owner**: Engineering & Command (`3.0.0`)
- **Rules**:
  - Only imported directed OpenStreetMap graphs with turn relations, vehicle weight/width/height limits, and active `road_observations` participate in routing.
  - Closed, flooded, obstructed, expired, disputed, and unverified bridge crossings are excluded before search. Expiry never implies reopening.
  - Candidate ranking compares lexicographic risk-exposure tuples (`(band_k_m, ..., band_1_m, total_m, minutes, edge_seq)`) before total distance; without verified edge speeds, routes display `"ETA unavailable"`.
  - Stale route approvals or routes affected by subsequent road closures return HTTP `409 Conflict`.

## 5. Supply Fairness & Custody (`allocation_policies`, `api/allocation.py`)
- **Owner**: Resources logistics officer (`version_num`)
- **Rules**:
  - Operational reservations require an approved policy version (`status='approved'`). Unapproved drafts allow read-only evaluation previews only.
  - Requests group by `(urgency, site, item/sku/formulation/strength, service_window)` to prevent duplicate requests from multiplying entitlement.
  - Per descending urgency tier (`critical`, `high`, `medium`, `low`), sequential CP-SAT stages maximize common minimum `projected_coverage_bp` (`10000 * covered_units >= floor_bp * approved_units`), then maximize sum of group `cov_bp`, then earlier expiry, shorter verified transport distance, and documented waiting/shortage rotation.
  - If any stage reaches `FEASIBLE` instead of `OPTIMAL`, the run is labeled `proposed_partial_review_required` and never marked `"Optimal"`.
  - Medicine requests block mismatches in strength, formulation, expiry, cold-chain proof, or receiving authorization without substitution.
  - Issued stock cannot return to `free_stock` automatically upon road closure; only explicit physical return handoffs reverse in-transit stock.
