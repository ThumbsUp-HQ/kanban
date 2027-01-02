# KAN-984 Primary Source Excerpts (r5)

Verbatim line-numbered excerpts generated directly from HEAD files.


## 1. Backend reset-rework-breaker capability & human-only guard
`kanban/api/v1/issue_workflow.py:L479-L492`
```
479:     """Reset tripped rework breaker for an issue. Requires human PROJECT_ADMIN authority."""
480:     async with timing_floor(floor_ms=25.0):
481:         if caller.is_agent_or_mcp_caller:
482:             raise ProblemException(
483:                 code="FORBIDDEN_AGENT",
484:                 status=403,
485:                 title="Forbidden Agent Action",
486:                 detail="Only human users can reset the rework loop circuit breaker",
487:             )
488:         issue = await svc.get_issue_or_404(session, caller, issue_key)
489:         await require_capability(
490:             session, caller, issue.id, Capability.ADMIN | Capability.EDIT | Capability.TRANSITION
491:         )
492: 
```

## 2. Backend require_capability bitwise-AND enforcement
`kanban/security/permissions.py:L210-L255`
```
210: async def require_capability(
211:     session: AsyncSession,
212:     principal_ctx: PrincipalContext,
213:     object_id: uuid.UUID,
214:     required: Capability,
215: ) -> Capability:
216:     """Enforce required capability with S3.4 anti-enumeration 404 discipline.
217: 
218:     - If caller lacks VIEW: raises 404 NOT_FOUND (never 403, preventing object existence leaks).
219:     - If caller holds VIEW but lacks required: raises 403 INSUFFICIENT_CAPABILITY.
220:     - Returns effective capabilities for serializer reuse.
221:     """
222:     caps = await evaluate_capabilities(session, principal_ctx, object_id)
223: 
224:     if Capability.VIEW not in caps:
225:         not_found()
226: 
227:     if (caps & required) != required:
228:         missing_mask = required & ~caps
229:         missing_caps = [name for cap, name in _ORDERED_CAPABILITIES if cap in missing_mask]
230:         cap_names = ", ".join(missing_caps) if missing_caps else str(required)
231: 
232:         if missing_mask & (Capability.ADMIN | Capability.DELETE | Capability.SHARE):
233:             role_hint = "requires Project Admin, Workspace Admin, or Server Admin role"
234:         elif missing_mask & (
235:             Capability.EDIT | Capability.COMMENT | Capability.TRANSITION | Capability.LINK
236:         ):
237:             role_hint = (
238:                 "requires Project Member, Project Admin, Workspace Admin, or Server Admin role"
239:             )
240:         elif missing_mask & Capability.VIEW:
241:             role_hint = (
242:                 "requires Project Viewer, Project Member, Project Admin, "
243:                 "Workspace Admin, or Server Admin role"
244:             )
245:         else:
246:             role_hint = "requires Project Admin, Workspace Admin, or Server Admin role"
247: 
248:         detail = f"Missing required capability: {cap_names} ({role_hint})."
249:         raise ProblemException(
250:             code="INSUFFICIENT_CAPABILITY",
251:             status=403,
252:             title="Insufficient Capability",
253:             detail=detail,
254:         )
255: 
```

## 3. Backend Capability IntFlag bitmask values (ADMIN=64, EDIT=4, TRANSITION=8 -> 76)
`kanban/security/lemmas/primitives.py:L55-L68`
```
55: class Capability(IntFlag):
56:     """Granular 8-bit capability bitmask matching S3.2 / KB-P1-13 bit positions."""
57: 
58:     NONE = 0
59:     VIEW = 1 << 0  # 1
60:     COMMENT = 1 << 1  # 2
61:     EDIT = 1 << 2  # 4
62:     TRANSITION = 1 << 3  # 8
63:     LINK = 1 << 4  # 16
64:     SHARE = 1 << 5  # 32
65:     ADMIN = 1 << 6  # 64
66:     DELETE = 1 << 7  # 128
67:     ALL = 0xFF  # 255
68: 
```

## 4. Frontend fail-closed isHydratedHumanPrincipal & canResetReworkBreaker helpers
`kanban/web/src/features/gates/types.ts:L236-L269`
```
236:   principal_type?: string | null | undefined;
237:   type?: string | null | undefined;
238:   is_agent?: boolean | null | undefined;
239: }
240: 
241: /**
242:  * Fail-closed check verifying the cached `/api/v1/auth/me` principal is hydrated
243:  * and represents a human user (not an agent or unhydrated session).
244:  */
245: export function isHydratedHumanPrincipal(me: MePrincipalLike | null | undefined): boolean {
246:   if (me == null) {
247:     return false;
248:   }
249:   return (
250:     me.principal_type?.toUpperCase() !== 'AGENT' &&
251:     me.type?.toUpperCase() !== 'AGENT' &&
252:     me.is_agent !== true
253:   );
254: }
255: 
256: /**
257:  * Fail-closed RBAC check matching backend `require_capability(
258:  *   session, caller, issue.id, Capability.ADMIN | Capability.EDIT | Capability.TRANSITION
259:  * )` where Python IntFlag `|` is a required bitmask (`(caps & 76) === 76`).
260:  * Every one of ADMIN, EDIT, and TRANSITION must be present.
261:  */
262: export function canResetReworkBreaker(capabilities: readonly string[] | null | undefined): boolean {
263:   return (
264:     Array.isArray(capabilities) &&
265:     capabilities.includes('ADMIN') &&
266:     capabilities.includes('EDIT') &&
267:     capabilities.includes('TRANSITION')
268:   );
269: }
```

## 5. IssueSurface hydrated human guard & bitwise-AND wiring
`kanban/web/src/features/drawer/IssueSurface.tsx:L547-L553`
```
547:   });
548:   const currentUserId = typeof cachedMe?.id === 'string' ? cachedMe.id : undefined;
549:   const isHumanUser = gates.isHydratedHumanPrincipal(cachedMe);
550: 
551:   const issueObjectId = typeof issue?.object_id === 'string' ? issue.object_id : undefined;
552:   const readObjectId = issueObjectId ?? (typeof issue?.id === 'string' ? issue.id : undefined);
553:   const readRevision =
```

## 6. IssueSurface IssueHeader wiring (isHumanUser && canResetVetoLock)
`kanban/web/src/features/drawer/IssueSurface.tsx:L2012-L2024`
```
2012:           <IssueHeader
2013:             issue={currentIssue}
2014:             mode={mode}
2015:             onClose={handleClose}
2016:             toggleFullScreen={handleToggleFullScreen}
2017:             projectStates={projectStates}
2018:             onStateChange={handleHeaderStateChange}
2019:             canClearVetoLock={isHumanUser && canResetVetoLock}
2020:             onClearVetoLock={() => {
2021:               setIsClearVetoModalOpen(true);
2022:             }}
2023:           />
2024:         )}
```

## 7. BoardCard fail-closed human & bitwise-AND wiring
`kanban/web/src/features/board/BoardCard.tsx:L225-L240`
```
225:   const rawCaps = (issue.capabilities as string[] | undefined) ?? currentUserCapabilities;
226:   const capabilities = rawCaps ?? ['EDIT', 'TRANSITION'];
227:   const canTransition =
228:     capabilities.includes('TRANSITION') ||
229:     capabilities.includes('EDIT') ||
230:     capabilities.includes('ADMIN');
231: 
232:   const cachedMe = queryClient?.getQueryData<{
233:     principal_type?: string | null;
234:     type?: string | null;
235:     is_agent?: boolean | null;
236:   }>(qk.me());
237:   const effectiveIsHumanUser = isHumanUser ?? isHydratedHumanPrincipal(cachedMe);
238:   const canClearVetoLock = effectiveIsHumanUser && canResetReworkBreaker(rawCaps);
239: 
240:   const resolvedStateName =
```

## 8. WorkflowStudioPage fail-closed human guard
`kanban/web/src/features/workflows/WorkflowStudioPage.tsx:L110-L120`
```
110:     type?: string | null;
111:     is_agent?: boolean | null;
112:   } | null>({
113:     queryKey: qk.me(),
114:     queryFn: () => Promise.resolve(null),
115:     enabled: false,
116:   });
117:   const isHumanUser = isHydratedHumanPrincipal(cachedMe);
118: 
119:   const [isBulkUnlockOpen, setIsBulkUnlockOpen] = useState(false);
120: 
```

## 9. Test-harness CSP header (source of 10 img-src data:image/* parser notices)
`kanban/web/e2e/support/csp.ts:L1-L6`
```
1: /**
2:  * Authoritative production Content-Security-Policy (CSP) header string.
3:  * Exact specification defined in S5.4 and shared with Vite preview server.
4:  */
5: export const PRODUCTION_CSP =
6:   "default-src 'none'; script-src 'self'; worker-src 'self'; style-src 'self'; img-src 'self' blob: data:image/png data:image/webp; font-src 'self'; connect-src 'self' wss:; media-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; require-trusted-types-for 'script'; trusted-types kanban-sanitizer kanban-worker dompurify";
```

## 10. Vite preview CSP binding
`kanban/web/vite.config.ts:L1-L22`
```
1: import { defineConfig } from 'vite';
2: import react from '@vitejs/plugin-react';
3: import { precompress } from './build/precompress.ts';
4: import { generateSbomWebPlugin } from './build/sbom.ts';
5: import { PRODUCTION_CSP } from './e2e/support/csp.ts';
6: 
7: export default defineConfig({
8:   plugins: [react(), precompress(), generateSbomWebPlugin()],
9:   worker: {
10:     format: 'es',
11:   },
12:   build: {
13:     outDir: 'dist',
14:     assetsDir: 'assets',
15:     sourcemap: false,
16:   },
17:   preview: {
18:     headers: {
19:       'Content-Security-Policy': PRODUCTION_CSP,
20:     },
21:   },
22: });
```
