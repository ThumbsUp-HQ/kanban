### UI/UX Specialist Review - KAN-954 (`feat/KAN-954` @ `e42b4e3f0`, non-visual perf)

**Scope Inspected:**
- `docs/qa/KAN-954/git-diff.patch`
- `docs/qa/KAN-954/primary-source-excerpts.md`
- `docs/qa/KAN-954/contract-sample.json`

**Findings:**
1. **Manifest Icon Parity:**
   - Both `kanban/web/public/manifest.json` and `kanban/web/public/manifest.webmanifest` replace missing `/favicon.ico` with `/favicon.svg` (`type: "image/svg+xml"`, `sizes: "any"`, `purpose: "any"`), matching `index.html:19`. Zero `/favicon.ico` references remain.
2. **Startup Query Deduplication (`AppShell` + `Sidebar`):**
   - `Sidebar.tsx` subscribes to the shared `qk.projects()` (`['projects']`, `staleTime: 60000`) query via `QueryClientContext` and `useQuery` (`enabled: Boolean(queryClient)`), using a lazy fallback `QueryClient` only when rendered standalone without a provider.
   - Initial mount skips the imperative `refresh()` when `queryClient` is present, cutting `/api/v1/projects/autocomplete?limit=500` startup requests from 2 to 1.
3. **Invalidation & Reorder Cache Safety:**
   - `invalidateQueries({ queryKey: qk.projects() })` performs a single deduplicated refetch refreshing both `AppShell` cache and `Sidebar` UI.
   - `updateFetchedProjects` writes to `queryClient.setQueryData<SwitcherProjectRecord[]>(qk.projects(), ...)` and preserves `identifier: p.key`, keeping `AppShell` and `Sidebar` synchronized on project creation, workspace switch, and `kb:projects-reordered` events.
4. **Pagination Prop & Regression Safety:**
   - `AppShell.tsx` passes `projectsHasMore={projectsHasMore}` to `<Sidebar />`, which falls back cleanly to `localProjectsHasMore` when omitted (`projectsHasMoreProp ?? localProjectsHasMore`).
   - Standalone `Sidebar` renders without `QueryClientProvider` retain the existing imperative fetch path.

**Non-Blocking Note:**
- `setLocalProjectsHasMore(result.hasMore)` inside `queryFn` is a minor side effect when `AppShell` already passes `projectsHasMoreProp`, though safe and useful for standalone provider-wrapped `Sidebar` renders.

**Verdict:** **`APPROVED`**


### UI/UX Specialist Delta Check - KAN-954 (`731ab59e0`)

**Screenshots Inspected:**
- `docs/qa/KAN-954/screenshots/switcher-desktop-1440x900-light.png`
- `docs/qa/KAN-954/screenshots/switcher-desktop-1440x900-dark.png`
- `docs/qa/KAN-954/screenshots/switcher-tablet-1024x768-light.png`

**Findings:**
- AppShell, Topbar, and Sidebar switcher render cleanly across all 3 viewports (`1440x900` light, `1440x900` dark, `1024x768` light with collapsed sidebar hamburger).
- Crisp WCAG AA contrast in both light and dark modes; no layout regressions.
- Zero offline or "Reconnecting..." banners.
- Non-blocking note: screenshots show the pre-KAN-943 onboarding strip copy (`"the llms.txt at anytime"`, expected before KAN-943 merges) and `"No accessible projects"` in the Home body while the Sidebar displays `Kanban Platform` from the mocked autocomplete endpoint.

**Verdict:** **`APPROVED`**
