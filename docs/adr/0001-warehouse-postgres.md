# ADR 0001: PostgreSQL is the warehouse (Docker Compose), not an AWS service

**Status:** accepted · **Context:** the blueprint says AWS is not recommended for the warehouse. **Decision:** the warehouse is PostgreSQL 16 in Docker Compose. Isolation between customers is enforced with real roles and GRANTs and tested by connecting as each role (oracle test O7), which needs a database whose privileges we control.
**Consequence:** Floci's RDS would also start a real PostgreSQL container and could host the warehouse later; it is not wired in. The AWS layer (ADR 0002) sits around the warehouse, not inside it.
