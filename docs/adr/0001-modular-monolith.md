# ADR 0001: Modular monolith with ports at external boundaries

## Status

Accepted.

## Decision

Use one FastAPI process with presentation, application, domain and infrastructure packages. Domain
and application depend only on domain contracts. SQLAlchemy, Redis, provider HTTP and FastAPI remain
outside those packages. The composition root constructs concrete adapters.

## Consequences

The contact flow remains easy to trace and deploy while provider and persistence adapters are
replaceable in tests. This avoids both route-level business logic and unnecessary microservice
coordination. New abstractions are added only for an actual external boundary.
