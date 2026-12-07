# UI Specialist Review - KAN-821 (SEC-DBRLS-011)

N/A - Non-UI / Non-API Internal Ticket.

KAN-821 hardens database RLS session context ordering (`SET LOCAL TRANSACTION READ ONLY` before `set_config`), removes managed-session `rls_bound` short-circuiting in `_do_orm_execute`, strengthens `BaseRepository` session/transaction assertions, and tightens `RLSSessionFactory.verify_non_bypass_role` startup verification with zero UI changes.
