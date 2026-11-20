# B3b research pooling contract v1

The three JSON snapshots are byte-identical copies of the approved B3a-2
matrices. All are **ASSUMED**, never enterprise-confirmed. Moderate is the main
research policy; Conservative and Permissive are separate controls.

An operator explicitly registers/activates a snapshot using
`SET_RESEARCH_POOLING_POLICY` with `mode=SIMULATION`, `study_id`, `actor`, and
business time `at`. The study must be within the declared scope; command time
must equal event time. No policy is activated by importing code or opening an
existing database. This is research configuration, not commercial authorization.

The aggregate stores immutable snapshots and an active version/hash/epoch.
Reusing a version with different content fails. Activating another version
advances epoch and revision. Re-registering the same active snapshot preserves
epoch, but a new event ID still journals a fact and advances inventory revision.
Exact event retries remain idempotent. The frozen `runtime_consumed=false`
describes the snapshot's design-package creation state; actual activation is
recorded by events, without rewriting the source JSON.

`content_hash` is SHA256 of UTF-8 JSON with sorted keys, compact separators,
no NaN, excluding the `content_hash` member. Catalog, route, scope, validity,
source, SAME/CROSS rules and all group limits are covered.

Orders preserve original `destination` and `owner`. New research facts are
explicit `customer_id`, `destination_id`, `identity_source`, and
`assumption_status=ASSUMED`; province is an exact catalog lookup. Customer is
never inferred from owner or destination. Unload declarations must agree with
the route. COST supplies canonical destinations to geometry while retaining
stored original labels, so aliases of the same stop can share an unload rank
without changing R006.

First-release search is same-province, same-lane. Permissive's cross-province
parameter is retained, but cross-province groups are excluded before permission
and geometry search. Separate same-province trips may serve different provinces
within one full-service arrangement.

Missing policies/identity and denied groups cannot reach geometry. Without a
complete candidate, business filtering yields SEARCH_UNKNOWN with explicit
DENIED/UNKNOWN counts and reasons, rather than physical infeasibility. A valid
complete candidate retains ADVICE_READY; original budget priorities remain.

Acceptance rechecks every saved trip against current policy and facts. START
persists generation/acceptance evidence on the first Shipment; WAIT records
evidence without locking future cargo. Policy changes trigger accepted-WAIT
review. F1 and WARN/INFO handling remain independent.

Store controls new v2 envelopes. Legacy v1 replay and exact retries retain
original facts. Omitting a version or putting v1 in payload cannot downgrade a
new request. Unknown envelope versions fail. SQL tables remain unchanged; an
older binary must not operate a journal containing unsupported policy events.

Controlled test matrices have separately versioned scope/time metadata and the
same approved numerical/SAME-CROSS rules. They do not edit these snapshots.
