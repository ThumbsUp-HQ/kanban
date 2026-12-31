# KAN-961 Primary Source Excerpts
## 1. kanban/api/deps.py (allowlist + get_optional_principal parity)
```python
120: MFA_PENDING_ALLOWED_ROUTES: Final[frozenset[tuple[str, str]]] = frozenset(
121:     {
122:         ("GET", "/api/v1/auth/session"),
123:         ("GET", "/api/v1/auth/me"),
124:         ("GET", "/api/v1/auth/mfa/status"),
125:         ("POST", "/api/v1/auth/logout"),
126:         ("POST", "/api/v1/auth/mfa/verify"),
127:         ("POST", "/api/v1/auth/totp/verify"),
128:         ("POST", "/api/v1/auth/recovery/verify"),
129:         ("POST", "/api/v1/auth/webauthn/authenticate/options"),
130:         ("POST", "/api/v1/auth/webauthn/assert/options"),
131:         ("POST", "/api/v1/auth/webauthn/assertion/options"),
132:         ("POST", "/api/v1/auth/webauthn/authenticate/verify"),
133:         ("POST", "/api/v1/auth/webauthn/assert/verify"),
134:         ("POST", "/api/v1/auth/webauthn/assertion/verify"),
135:         ("POST", "/api/v1/auth/mfa/totp/enroll"),
136:         ("POST", "/api/v1/auth/mfa/totp/confirm"),
137:         ("POST", "/api/v1/auth/mfa/totp/verify"),
138:         ("POST", "/api/v1/auth/totp/enroll"),
139:         ("POST", "/api/v1/auth/totp/enroll/verify"),
140:         ("POST", "/api/v1/auth/webauthn/register/options"),
141:         ("POST", "/api/v1/auth/webauthn/registration/options"),
142:         ("POST", "/api/v1/auth/webauthn/register/verify"),
143:         ("POST", "/api/v1/auth/webauthn/registration/verify"),
144:     }
145: )
185:     if getattr(request.state, "allow_mfa_pending", False):
186:         return True
187: 
188:     endpoint = raw_scope.get("endpoint") if isinstance(raw_scope, dict) else None
189:     if endpoint and getattr(endpoint, "allow_mfa_pending", False):
190:         return True
191: 
192:     return (method, path) in MFA_PENDING_ALLOWED_ROUTES
224:     allow_mfa = is_mfa_pending_route_allowed(request)
225: 
226:     if principal.mfa_pending and not allow_mfa:
227:         raise ProblemException(
270:     allow_mfa = is_mfa_pending_route_allowed(request)
271: 
272:     if principal.mfa_pending and not allow_mfa:
273:         request.state.mfa_pending_principal = True
274:         request.state.caller_principal = None
275:         return None
```
## 2. kanban/api/v1/auth_webauthn.py (_reject_mfa_pending guards)
```python
977: @router.get("/credentials")
978: async def list_credentials(
983:     _reject_mfa_pending(principal)
1031: @router.patch("/credentials/{credential_id}")
1032: async def rename_credential(
1039:     _reject_mfa_pending(principal)
1105: @router.delete("/credentials/{credential_id}")
1106: async def delete_credential(
1115:     _reject_mfa_pending(principal)
```
## 3. kanban/api/v1/auth_mfa.py (_reject_mfa_pending def + guards)
```python
61: def _reject_mfa_pending(principal: PrincipalContext) -> None:
62:     """Reject mfa_pending sessions from credential management and status endpoints."""
63:     if getattr(principal, "mfa_pending", False):
64:         raise ProblemException(
730: @router.delete("/totp")
731: async def delete_totp(
739:     _reject_mfa_pending(principal)
937: @router.post("/recovery/regenerate")
938: @router.post("/recovery-codes/generate", include_in_schema=False)
939: async def regenerate_recovery_codes(
947:     _reject_mfa_pending(principal)
```
## 4. KAN-918 Non-Reversion (group-aware admin role bindings)
```python
234:             "WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) "
235:             "OR EXISTS (SELECT 1 FROM role_bindings "
236:             "WHERE (principal_id = :p_id OR principal_id = ANY(app_effective_principal_set())) "
237:             "AND ((role = 'SERVER_ADMIN' AND scope_type = 'server') "
238:             "OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))) LIMIT 1"
```
