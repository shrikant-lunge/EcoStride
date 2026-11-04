# EcoStride Green Impact Module

## PRD, Architecture, Data Flow, Backend/Frontend Flow and GitHub Copilot Prompt

**Status:** Developer handoff specification\
**Existing stack (user-confirmed):** React + Vite, Flask, Firebase
Realtime Database, existing five-alternative route engine, OSRM
integration. Frontend on Vercel; backend on AWS.\
**Scope:** Software MVP now; EcoNode hardware integration later.

> **Repository truth rule:** Exact filenames, API paths, route response
> fields, score formula/range, Firebase paths, auth roles and map
> components have not been verified in this document. Copilot MUST
> inspect the repository before coding. It must not invent these
> details.

# 1. Executive Summary

Green Impact is a separate module inside the existing EcoStride
application. It reuses the existing routing pipeline. After the existing
engine calculates five route alternatives, the system selects the
alternative with the **maximum existing pollution-exposure score** and
stores one minimal, anonymised route observation through the Flask
backend in Firebase.

A separate Green Impact Dashboard reads aggregated observations,
identifies repeated candidate road segments and renders them as map
polylines. It supports corridor review and, if existing authorisation
permits, basic plantation-drive planning.

The route score is **modelled exposure**, not a direct roadside
pollution measurement. The dashboard must distinguish: -
`modelled_route_exposure`: score from the existing route engine; -
`repeated_candidate`: segment repeatedly appearing in observations; -
`sensor_observation`: future EcoNode measurement; - `reviewed_site`:
site reviewed for physical/environmental suitability.

Never label an unverified modelled corridor as a confirmed pollution
hotspot.

# 2. Goals

1.  Capture one highest-exposure route observation per eligible
    successful route search.
2.  Preserve existing route calculation, five alternatives, ranking,
    response contract and user route selection.
3.  Store minimum data required for corridor analysis.
4.  Aggregate observations into candidate road segments/corridors.
5.  Display candidate corridors as polylines in a separate dashboard.
6.  Show observation count, score, date range and evidence status.
7.  Support basic plantation planning subject to existing admin
    authorisation.
8.  Keep the design compatible with future EcoNode measurements.

# 3. Non-goals

Do not: - Replace or modify the existing routing engine, OSRM
integration, route score formula, weights, labels or ranking. -
Calculate routes a second time. - Store all five routes; only the
maximum-exposure alternative is observed. - Store user identity, UID,
email, exact source/destination addresses, device fingerprint or
individual journey history. - Treat route-derived scores as measured
PM2.5/PM10/AQI. - Automatically declare a road suitable for
plantation. - Claim a quantified pollution reduction from tree
planting. - Implement EcoNode firmware/sensor ingestion in this task. -
Add a new microservice, database, queue or paid dependency without
approval.

# 4. Functional Requirements

## FR-01: Select the maximum-exposure route

-   Hook into the existing successful result after the five alternatives
    have already been calculated.
-   Select the route with the maximum value of the **actual existing
    pollution-exposure score**.
-   Do not select by the word "industrial" unless source code proves
    that label is the authoritative score classification.
-   Discover the real score field, type, range and direction from code.
    Do not invent them.
-   Handle missing, null, non-numeric, NaN/infinite values and invalid
    geometry.
-   If scores tie, use a deterministic tie-breaker based on existing
    route ID/order and document it.
-   If fewer than five alternatives are returned, do not fabricate
    routes. Handle valid returned alternatives according to the
    discovered API contract and document behaviour.

## FR-02: Trigger and failure isolation

-   Create an observation only after successful route calculation and
    valid route geometry/score.
-   No observation on failed, cancelled, empty or invalid route results.
-   Capture the highest-exposure alternative regardless of which
    alternative the user selects for navigation.
-   Prevent duplicate writes caused by React re-renders, retries or
    double-clicks.
-   Observation persistence is best-effort: Firebase failure must not
    fail or delay route results.
-   Do not expose secrets or sensitive geometry in routine logs.

## FR-03: Minimal observation data

Logical fields: - server-generated observation ID; - existing route
ID/index only if useful and non-identifying; - actual route geometry; -
existing exposure score; - source type `modelled_route_exposure`; -
score/model version if available, otherwise documented implementation
version; - server timestamp; - processing status.

Never store: - user name/email/UID/account ID/auth token; - exact
origin/destination coordinates or addresses as separate fields; - raw
request, selected navigation route or the other four alternatives; -
device fingerprint.

Route geometry itself may reveal movement patterns. Apply access
controls, retention policy and aggregate before public display. Do not
claim that geometry is fully anonymous.

## FR-04: Backend validation

Flask must validate geometry type, coordinate count, numeric
coordinates, geographic bounds, score type and payload size; assign ID
and timestamp server-side; reject/ignore client identity fields; apply
deduplication/rate limiting using existing infrastructure; and write to
Firebase using backend credentials only.

Discover the existing score range. If no explicit range exists, validate
finite numeric values and document that limitation rather than inventing
a range.

## FR-05: Road-segment aggregation

Do not draw every raw route observation as an independent public
polyline.

-   Split/match route geometry into comparable road segments.
-   Prefer stable road-segment IDs/map matching if already available.
-   Otherwise propose a deterministic spatial matching method and
    document its limitations. Simple coordinate rounding is not exact
    road matching and may merge nearby parallel roads.
-   Aggregate observation count, mean exposure, first/last timestamps
    and source type.
-   Apply a configurable minimum observation threshold before publishing
    a repeated candidate.
-   Suggested initial threshold: **5 observations**, configurable and
    explicitly a prototype threshold, not scientifically validated.
-   Make aggregation idempotent; reprocessing an observation must not
    increment counts twice.
-   Keep modelled and future sensor evidence separate.

For MVP, use the simplest safe implementation compatible with existing
Firebase/backend infrastructure. Do not add Celery, Redis, cron, Cloud
Functions or another database unless already present or approved.

## FR-06: Green Impact Dashboard

-   Separate module/page inside existing React app.
-   Reuse current map library, map components, API client, navigation
    and styling system.
-   Render aggregated candidate road geometries as polylines.
-   Loading, empty, error/retry and stale-data states.
-   Filters only for fields actually returned by backend.
-   Selecting a corridor shows score, count, date range, source type,
    evidence status and review status.
-   Distinguish insufficient-evidence observations from repeated
    candidates.
-   Never label modelled data as measured AQI/PM values.

## FR-07: Basic plantation planning

If existing secure admin/reviewer authorisation exists, allow authorised
users to create/update a plan linked to a corridor.

Logical fields: plan ID, corridor ID, status (`proposed`,
`under_review`, `approved`, `in_progress`, `completed`, `rejected`),
proposed species, optional provisional quantity, site suitability notes,
water/maintenance considerations and timestamps.

Species suggestions are preliminary and require local
horticulture/municipal expert review. Do not infer soil, water, land
ownership, utility clearance, roadside space or safety from exposure
scores.

If no secure admin role exists, keep MVP read-only and document the
blocker. Do not invent hard-coded admin credentials or bypasses.

## FR-08: Future EcoNode

Allow future source types in the design, but do not implement sensor
ingestion in this task unless separately approved. A fixed EcoNode
measures its location, not an entire road corridor. Keep sensor
observations separate from route-derived modelled observations.

# 5. Logical Data Model

These examples are illustrative. Inspect existing Firebase conventions
before choosing actual paths or field names.

### Route observation

``` json
{
  "id": "server_generated_id",
  "routeId": "existing_route_identifier_if_available",
  "geometry": {
    "type": "LineString",
    "coordinates": [
      [77.7521, 20.9321],
      [77.7550, 20.9350]
    ]
  },
  "exposureScore": 82.5,
  "sourceType": "modelled_route_exposure",
  "scoreVersion": "existing_or_documented_version",
  "observedAt": 1793779200000,
  "processingStatus": "pending"
}
```

GeoJSON coordinate order is `[longitude, latitude]`; verify the current
route format and convert explicitly at the boundary if required. Example
coordinates/scores are not real readings.

### Aggregated segment

``` json
{
  "segmentId": "stable_or_generated_segment_id",
  "geometry": {"type": "LineString", "coordinates": []},
  "meanExposureScore": 78.4,
  "observationCount": 12,
  "firstObservedAt": 1793000000000,
  "lastObservedAt": 1793779200000,
  "sourceType": "modelled_route_exposure",
  "evidenceStatus": "repeated_candidate",
  "aggregationVersion": "v1",
  "updatedAt": 1793779200000
}
```

### Plantation plan

``` json
{
  "planId": "server_generated_id",
  "corridorId": "candidate_corridor_id",
  "status": "proposed",
  "species": [],
  "proposedQuantity": null,
  "siteSuitabilityNotes": "",
  "createdAt": 1793779200000,
  "updatedAt": 1793779200000
}
```

# 6. Proposed Firebase Logical Organisation

Inspect current Firebase paths and rules first. These are logical
groupings, not mandatory literal paths.

``` text
<existing-firebase-root>/
  greenImpact/
    routeObservations/
    roadSegments/
    candidateCorridors/
    plantationPlans/
    metadata/
      aggregationConfig/
```

Raw observation writes: backend only. Public reads: aggregated/published
corridor data only, according to product-owner policy. Plantation-plan
writes: existing authorised admin/reviewer only.

# 7. System Architecture

``` mermaid
flowchart TB
    U[EcoStride user] --> FE[Existing React + Vite frontend]
    FE --> ROUTE[Existing route search]
    ROUTE --> API[Existing Flask backend]
    API --> ENGINE[Existing route engine and OSRM]
    ENGINE --> FIVE[Five existing route alternatives]
    FIVE --> SELECT[Select maximum existing exposure score]
    SELECT --> OBS[Build minimal observation]
    OBS --> VALIDATE[Validate and deduplicate]
    VALIDATE -->|valid| DB[(Firebase RTDB)]
    VALIDATE -->|invalid/failure| LOG[Safe logging; route response continues]
    DB --> AGG[Aggregation logic]
    AGG --> SEG[Aggregated road segments]
    SEG --> CORR[Candidate corridors]
    CORR --> READ[Green Impact read API]
    READ --> DASH[Separate Green Impact Dashboard]
    DASH --> MAP[Map polylines, filters, details]
    DASH --> PLAN[Plantation planning UI]
    PLAN --> WRITE[Protected plan API]
    WRITE --> DB
    NODE[Future EcoNode] -. later phase .-> SENSOR[Separate sensor ingestion]
    SENSOR -. distinct evidence type .-> DB
```

# 8. End-to-End Sequence

``` mermaid
sequenceDiagram
    actor User
    participant UI as Existing React route UI
    participant API as Existing Flask backend
    participant Engine as Existing route engine
    participant DB as Firebase
    participant Green as Green Impact Dashboard

    User->>UI: Enter source/destination; Find Routes
    UI->>API: Existing route request
    API->>Engine: Existing route calculation
    Engine-->>API: Existing alternatives
    API-->>UI: Existing route response, unchanged
    Note over API: Select maximum existing exposure score
    API->>API: Validate and create minimal observation
    API->>DB: Best-effort idempotent write
    Note over API,UI: Write failure must not break route search
    Green->>API: Request candidate corridors
    API->>DB: Read aggregated corridor data
    DB-->>API: Aggregated records
    API-->>Green: Corridor geometry and metadata
    Green->>Green: Render polylines and details
    User->>Green: Select corridor
    Green->>API: Create/update plan (authorised only)
    API->>DB: Validate role and save plan
    DB-->>API: Save result
    API-->>Green: Updated plan
```

# 9. Backend Flow

## 9.1 Capture

Preferred location: backend, immediately after existing route
calculation returns alternatives, at the point that minimally changes
current architecture.

1.  Run existing route calculation once.
2.  Preserve existing response and behaviour.
3.  Read valid alternatives from actual response structure.
4.  Select maximum existing exposure score.
5.  Validate geometry.
6.  Create server-side observation.
7.  Apply deduplication/idempotency.
8.  Write to Firebase using existing backend initialisation.
9.  Catch persistence failures; log safely; return the original route
    response unchanged.

If backend capture is not feasible, explain why and propose the smallest
safe alternative before implementation. Do not silently move logic to
frontend.

## 9.2 Read operations

Conceptual operations (not fixed endpoint names): - list candidate
corridors with pagination/filters; - get one corridor's details; -
summary counts; - list plans for a corridor; - create/update plan for
authorised reviewer.

Follow existing Flask route prefixes, response shapes and error
conventions. Reuse equivalent existing endpoints if present.

## 9.3 Aggregation

Choose based on existing infrastructure: write-time service, existing
scheduled/manual task, or read-time aggregation only if prototype data
volume is small. No new queue/service without approval. Ensure
reprocessing is idempotent.

# 10. Frontend Flow

## Existing route search (minimal change)

1.  User enters source/destination.
2.  User clicks Find Routes.
3.  Existing API call and route calculation run.
4.  Existing UI receives and displays the same alternatives.
5.  Backend captures highest-exposure alternative as a best-effort side
    effect.
6.  User's chosen navigation route remains unchanged.
7.  No intrusive popup required.

## Green Impact module

1.  User opens Green Impact from existing navigation.
2.  Dashboard loads summary and corridor records.
3.  Map renders candidate road segments as polylines.
4.  Filters update visible corridors.
5.  Selecting a line/card opens corridor details.
6.  Details show exposure score, observation count, date range, source
    and evidence/review status.
7.  Authorised reviewer may create/update a plantation plan.
8.  Public viewer is read-only.

Required states: loading, empty/no candidates, error/retry,
stale/last-updated, insufficient evidence. No fake production metrics or
hard-coded demo records.

# 11. Security and Privacy

-   Firebase service-account credentials remain backend-only.
-   Review current RTDB security rules before deployment.
-   Raw observation writes backend-only.
-   Public reads limited to approved aggregated records.
-   Plan writes require existing authorisation.
-   Do not store identity, exact origin/destination or personal journey
    history.
-   Do not log full geometry in routine production logs.
-   Add payload limits and rate limiting consistent with current
    infrastructure.
-   Define raw-observation retention before broad public deployment.
-   Route geometry may still be sensitive even without direct
    identifiers.

# 12. Acceptance Criteria

1.  Existing route search still returns/displays the same alternatives.
2.  No second OSRM/route-engine request is introduced.
3.  Maximum existing exposure score is selected correctly.
4.  Highest-exposure route is captured regardless of user's navigation
    selection.
5.  Invalid score/geometry creates no observation.
6.  Firebase failure does not break route search.
7.  Retries/re-renders do not inflate observation counts.
8.  No user identity or exact source/destination fields are stored.
9.  Firebase writes happen through backend only.
10. Aggregation is deterministic and idempotent.
11. Minimum observation threshold is configurable.
12. Low-count segments are not called repeated candidates.
13. Dashboard renders aggregated geometries as polylines.
14. Modelled exposure and future sensor readings remain distinct.
15. Details show score, count, date range and evidence status.
16. Plan writes use existing secure authorisation.
17. Mobile layout is usable.
18. Tests cover selection, validation, duplicates, aggregation and
    Firebase failure.
19. Existing tests/build pass or pre-existing failures are documented.
20. No unrelated refactor/dependency is introduced.

# 13. Test Plan

### Selection

-   Five routes with distinct scores: maximum selected.
-   Maximum at first/middle/last position.
-   Tie: deterministic tie-break.
-   Missing/invalid score.
-   All scores invalid.
-   Empty alternatives.
-   Invalid/missing geometry.

### Backend

-   Valid observation accepted.
-   Invalid geometry, out-of-bounds coordinates, NaN/infinite score
    rejected.
-   Excessive payload rejected.
-   Identity fields ignored/rejected.
-   Duplicate not counted twice.
-   Firebase unavailable: route response still succeeds.
-   No credentials/secrets in response/logs.

### Aggregation

-   Same segment aggregates correctly.
-   Nearby parallel roads are not incorrectly merged.
-   Threshold not met = insufficient evidence.
-   Threshold met = repeated candidate.
-   Reprocessing does not increment count.
-   Different evidence types remain separate.

### Frontend

-   Loading, empty, error and success states.
-   Polylines render with correct coordinate conversion.
-   Corridor selection opens correct details.
-   Filters work.
-   Mobile layout works.
-   Public viewer has no admin controls.
-   Backend rejects unauthorised plan writes.

# 14. Delivery Stages

**Stage 0 --- Repository discovery (mandatory, read-only):** inspect
real files, route response, score logic, geometry format, Firebase,
auth, map, API conventions and tests. Return report. No edits.

**Stage 1 --- Observation capture:** max-score selection, backend-only
best-effort write, deduplication and tests. Preserve route behaviour.

**Stage 2 --- Aggregation:** road-segment matching, statistics,
threshold, idempotency and tests.

**Stage 3 --- Dashboard:** separate React module, map polylines,
filters, corridor details and responsive states.

**Stage 4 --- Plantation planning:** protected reviewer workflow only if
existing auth supports it. Otherwise read-only MVP.

**Stage 5 --- EcoNode:** separate future sensor evidence and ingestion.

# 15. GitHub Copilot Master Prompt

Copy this prompt into Copilot Chat with the EcoStride repository open:

``` text
You are modifying the EXISTING EcoStride repository. Follow the accompanying Green Impact PRD.

ABSOLUTE RULE: DO NOT GUESS OR HALLUCINATE. Do not invent filenames, functions, route response fields, Firebase paths, API endpoints, auth roles, map components, environment variables, score formulas, dependencies or test commands. The repository source code is the source of truth.

WORK IN STAGES. DO NOT IMPLEMENT ALL STAGES IN ONE PASS.

STAGE 0 — READ-ONLY DISCOVERY. MAKE NO CODE CHANGES.
1. Inspect repository tree and actual frontend/backend entry points.
2. Read the existing frontend route-search component, API service and route response handling.
3. Read the actual Flask route endpoint and full route-calculation pipeline.
4. Identify how the five route alternatives are represented.
5. Identify the exact pollution-exposure score field, type, range (if defined), meaning and implementation location.
6. Identify geometry encoding and coordinate order. Determine whether it is GeoJSON [longitude, latitude], Leaflet [latitude, longitude], encoded polyline or another representation. Never assume.
7. Identify where alternatives are produced and where response is returned.
8. Inspect Firebase initialisation, actual database paths, security rules if present and read/write conventions.
9. Inspect authentication/authorisation and existing admin/reviewer roles. Do not invent roles.
10. Identify existing map library/components and polyline rendering.
11. Identify navigation, design system, API client, responsive patterns, loading/error conventions.
12. Inspect tests and actual test/build/lint commands.
13. Identify existing deduplication, rate limiting, logging, configuration and scheduled-task infrastructure.

Return a discovery report containing:
A. Exact relevant file paths.
B. Actual route response shape, supported by source code.
C. Exact score field and scoring implementation location.
D. Geometry format and coordinate order.
E. Firebase initialisation/path conventions.
F. Existing auth/role model.
G. Map library/component.
H. Tests and commands.
I. Unknowns/blockers.

If a detail cannot be verified, state exactly: "NOT FOUND — NEEDS PRODUCT OWNER DECISION". Do not fill gaps with guesses.

STOP after Stage 0. Do not edit code. Wait for approval.

STAGE 1 — ROUTE OBSERVATION CAPTURE. ONLY AFTER APPROVAL.
1. Preserve existing route calculation, alternatives, ordering, score formula, response contract and frontend selection.
2. Never call OSRM or route engine a second time.
3. Select maximum value of the actual existing exposure score from already-calculated alternatives.
4. Do not use "industrial" label as proxy unless source proves it is authoritative. Requirement is maximum existing exposure score.
5. Handle invalid/missing score and geometry safely; never fabricate values.
6. Capture only after successful route calculation.
7. Prefer backend-side capture using existing Flask/Firebase patterns. If not feasible, explain why and ask before choosing another approach.
8. Store only minimal observation data. Never store user name, email, UID, account ID, auth token, device fingerprint, exact origin/destination, raw request, selected navigation route or other four alternatives.
9. Generate ID and timestamp server-side.
10. Add idempotency/deduplication for retries, double-clicks and React re-renders.
11. Firebase write failure MUST NOT fail or delay existing route response. Log safely without credentials or full geometry.
12. Keep Firebase service credentials out of frontend.
13. Add focused tests for max-score selection, tie, invalid values, geometry validation, duplicates and Firebase failure.
14. No new microservice/database/paid dependency.

After Stage 1, report exact changed files, actual data/API changes, tests run and results, manual verification and risks. Stop for approval.

STAGE 2 — AGGREGATION. ONLY AFTER APPROVAL.
1. Aggregate observations into comparable road segments.
2. Prefer stable road-segment IDs/map matching if already available.
3. If not available, propose a deterministic spatial method and explain limitations BEFORE coding. Do not claim coordinate rounding is exact road matching. Avoid merging nearby parallel roads.
4. Isolate matching behind a service/function for future replacement.
5. Calculate count, mean exposure, first/last timestamps and evidence status.
6. Use configurable initial threshold 5, explicitly a prototype threshold, not scientifically validated.
7. Make aggregation idempotent.
8. Keep modelled route and future sensor evidence separate.
9. Do not add Celery, Redis, cron, Cloud Functions or another DB unless already present and approved.
10. Add tests for grouping, threshold, idempotency and nearby parallel roads.

Report files, tests, matching limitations and operational requirements. Stop for approval.

STAGE 3 — DASHBOARD. ONLY AFTER APPROVAL.
1. Add a separate Green Impact page/module INSIDE existing app. Reuse router, layout, design system, API client and existing map library.
2. Do not create a separate frontend app.
3. Render aggregated geometries as polylines using correct coordinate conversion.
4. Add loading, empty, error/retry and stale-data states.
5. Add filters only for fields actually returned by backend.
6. Show exposure score, observation count, date range, source type, evidence status and review status on corridor selection.
7. Clearly label route-derived values MODELLED. Never label them measured AQI/PM values.
8. No fake metrics or hard-coded production data.
9. Responsive desktop/mobile UI.
10. Add frontend tests if a test framework exists.

Report files, tests and manual verification. Stop for approval.

STAGE 4 — PLANTATION PLANNING. ONLY AFTER APPROVAL.
1. Inspect existing authorisation first.
2. Reuse secure admin/reviewer role if it exists. If not, keep MVP read-only and report blocker. No hard-coded credentials or role bypass.
3. Allow authorised reviewer to record proposed species, optional provisional quantity, site suitability notes and plan status.
4. Species suggestions are preliminary and require local expert review.
5. Do not infer soil, water, land permission, underground utilities, road safety or suitability from exposure score.
6. Add permission tests.

GLOBAL RULES
- Read files before editing.
- Make smallest possible changes and follow repository conventions.
- No unrelated refactor.
- No silent API/response changes.
- No dependency additions without explaining and requesting approval.
- Never commit secrets.
- No fake production data.
- Comments only for non-obvious logic.
- Run existing tests/build/lint and report actual results. Never claim unrun commands passed.
- If tests cannot run, explain why.
- If requirements conflict with existing code, stop and explain; do not improvise.
- Keep modelled exposure, future sensor measurements and reviewed plantation sites as separate evidence/status categories.
- Do not claim quantified plantation pollution reduction without validated methodology.

At the end of each approved stage provide:
1. Summary.
2. Exact files added/modified.
3. Actual API/data contract changes.
4. Firebase path/rules changes.
5. Tests run and real results.
6. Manual verification steps.
7. Limitations and next-stage prerequisites.

BEGIN WITH STAGE 0 ONLY. DO NOT MODIFY ANY FILE UNTIL YOU HAVE RETURNED THE DISCOVERY REPORT AND RECEIVED MY APPROVAL.
```

# 16. First Copilot Message

Use this first if you want to keep the initial request short:

``` text
I have added the EcoStride Green Impact PRD to this repository. Start with Stage 0 repository discovery only. Do not edit files. Inspect the real route calculation flow, five-route response, exposure score implementation, geometry format, Firebase setup, authentication, map components and tests. Return exact file paths and source-backed findings. Mark anything you cannot verify as NOT FOUND. Wait for my approval before coding.
```

# 17. Product Owner Decisions

Copilot must surface these questions if the repository does not answer
them: 1. Does a larger existing score mean higher exposure? 2. Can the
route engine return fewer than five alternatives? 3. What spatial
road-segment matching method/tolerance is appropriate? 4. How long
should raw observations be retained? 5. Is the dashboard public
read-only or login-only? 6. Does an existing admin/reviewer role support
plan editing? 7. Is plantation-plan editing part of MVP or a later
stage?

**Recommended MVP:** observation capture → aggregation → map dashboard →
corridor details. Defer plantation editing if secure reviewer
authorisation is unavailable. Integrate EcoNode later as a separate
measurement source.

**Final invariant:** the highest-exposure alternative is recorded for
environmental analysis. It must never replace the route selected by the
user for navigation.
