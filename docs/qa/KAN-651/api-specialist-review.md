# API Specialist Review - KAN-651 (SEC-CNTWEB-007)

N/A - Non-UI / Non-API Internal Ticket.

KAN-651 hardens `kanban/repos/url_policy.py` (`_SCP_PATTERN`, `_validate_parsed_authority` rejecting leading-dash usernames/hostnames and catching out-of-range/non-numeric `parsed.port` `ValueError` via `RepoUrlRejectedError("INVALID_PORT")`) and `kanban/repos/mirror.py` (fail-closed `SSH_HARDENING_REQUIRED` invariant ensuring `core.sshCommand` is never omitted for SSH mirrors). Existing API routes, DTO schemas, and authorized status codes remain unchanged while invalid ports return HTTP 400 (`ProblemException`) instead of unhandled 500 `ValueError`.
