# KAN-984 Primary Source Excerpts (r4)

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

## 2. Frontend hasIssuePermission evaluator (1:1 with ADMIN | EDIT | TRANSITION)
`kanban/web/src/features/drawer/permissions.ts:L53-L84`
```
53: export function hasIssuePermission(
54:   issue: PermissionBearerIssue | null | undefined,
55:   permissionKey: string,
56: ): boolean {
57:   if (!issue) return false;
58: 
59:   if (Array.isArray(issue.issue_permissions)) {
60:     return issue.issue_permissions.includes(permissionKey);
61:   }
62: 
63:   if (Array.isArray(issue.capabilities)) {
64:     if (issue.capabilities.includes('ADMIN')) return true;
65:     if (permissionKey === 'issue:view' || permissionKey.startsWith('field:view')) {
66:       return (
67:         issue.capabilities.includes('VIEW') ||
68:         issue.capabilities.includes('VIEWER') ||
69:         issue.capabilities.includes('EDIT')
70:       );
71:     }
72:     if (permissionKey === 'issue:comment') {
73:       return issue.capabilities.includes('COMMENT') || issue.capabilities.includes('EDIT');
74:     }
75:     if (permissionKey === 'issue:transition') {
76:       return issue.capabilities.includes('TRANSITION') || issue.capabilities.includes('EDIT');
77:     }
78:     if (permissionKey === 'issue:delete') {
79:       return issue.capabilities.includes('DELETE') || issue.capabilities.includes('ADMIN');
80:     }
81:     return issue.capabilities.includes('EDIT');
82:   }
83: 
84:   return false;
```

## 3. IssueSurface IssueHeader wiring (isHumanUser && canTransition)
`kanban/web/src/features/drawer/IssueSurface.tsx:L2014-L2026`
```
2014:           <IssueHeader
2015:             issue={currentIssue}
2016:             mode={mode}
2017:             onClose={handleClose}
2018:             toggleFullScreen={handleToggleFullScreen}
2019:             projectStates={projectStates}
2020:             onStateChange={handleHeaderStateChange}
2021:             canClearVetoLock={isHumanUser && canTransition}
2022:             onClearVetoLock={() => {
2023:               setIsClearVetoModalOpen(true);
2024:             }}
2025:           />
2026:         )}
```

## 4. BoardCard capability & human guard
`kanban/web/src/features/board/BoardCard.tsx:L225-L242`
```
225:   const capabilities = rawCaps ?? ['EDIT', 'TRANSITION'];
226:   const canTransition =
227:     capabilities.includes('TRANSITION') ||
228:     capabilities.includes('EDIT') ||
229:     capabilities.includes('ADMIN');
230: 
231:   const cachedMe = queryClient?.getQueryData<{
232:     principal_type?: string | null;
233:     type?: string | null;
234:     is_agent?: boolean | null;
235:   }>(qk.me());
236:   const isCachedAgent =
237:     cachedMe?.principal_type?.toUpperCase() === 'AGENT' ||
238:     cachedMe?.type?.toUpperCase() === 'AGENT' ||
239:     cachedMe?.is_agent === true;
240:   const effectiveIsHumanUser = isHumanUser ?? !isCachedAgent;
241:   const canClearVetoLock = effectiveIsHumanUser && canTransition;
242: 
```

## 5. Test-harness CSP header (source of 10 img-src data:image/* parser notices)
`kanban/web/e2e/support/csp.ts:L1-L6`
```
1: /**
2:  * Authoritative production Content-Security-Policy (CSP) header string.
3:  * Exact specification defined in S5.4 and shared with Vite preview server.
4:  */
5: export const PRODUCTION_CSP =
6:   "default-src 'none'; script-src 'self'; worker-src 'self'; style-src 'self'; img-src 'self' blob: data:image/png data:image/webp; font-src 'self'; connect-src 'self' wss:; media-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; require-trusted-types-for 'script'; trusted-types kanban-sanitizer kanban-worker dompurify";
```

## 6. Vite preview CSP binding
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
