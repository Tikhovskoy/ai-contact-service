# ADR 0002: Persist first and expose degraded delivery states

## Status

Accepted.

## Decision

Critical database failure returns `503` before AI/email side effects. AI is always best effort.
Owner and user emails are attempted independently and each result is persisted. Both sent produces
`201`; any retry-required delivery produces `202`. Idempotency is protected by an HMAC-scoped key and
a unique database constraint.

## Consequences

Users do not need to resubmit a safely stored contact because an optional provider is unavailable.
Operations can distinguish a lost request from a queued side effect. A background outbox worker is a
future improvement; the public status model already supports it without contract changes.
