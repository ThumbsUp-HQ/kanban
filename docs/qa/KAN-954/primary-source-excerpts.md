# KAN-954 Primary Source Excerpts

## 1. `kanban/web/public/manifest.json` & `manifest.webmanifest` (line 12)
```json
  "icons": [
    {
      "src": "/favicon.svg",
      "sizes": "any",
      "type": "image/svg+xml",
      "purpose": "any"
    }
  ]
```
Matches `kanban/web/index.html:19` (`<link rel="icon" href="/favicon.svg" type="image/svg+xml" />`).

## 2. `kanban/web/src/app/AppShell.tsx` (lines 289-304, 586-588)
`AppShell` already queries `qk.projects()` with `staleTime: 60000` and tracks `projectsHasMore`.
Now passes `projectsHasMore={projectsHasMore}` to `<Sidebar />`:
```tsx
          projectCapabilities={effectiveProjectCaps}
          projectsHasMore={projectsHasMore}
          triggerButtonRef={hamburgerButtonRef}
```

## 3. `kanban/web/src/app/Sidebar.tsx` (shared `qk.projects()` cache)
Uses `QueryClientContext` with local fallback `QueryClient` (same pattern as `useActiveWorkspace.ts`):
```tsx
  const queryClient = useContext(QueryClientContext);
  const activeQueryClient = queryClient ?? getFallbackQueryClient();
  const projectsQuery = useQuery<SwitcherProjectRecord[]>(
    {
      queryKey: qk.projects(),
      queryFn: async ({ signal }) => {
        const result = await fetchProjectsForSwitcher({ limit: 500, signal });
        setLocalProjectsHasMore(result.hasMore);
        return result.items;
      },
      enabled: Boolean(queryClient),
      staleTime: 60000,
    },
    activeQueryClient,
  );
  const effectiveFetchedProjects: ProjectNavData[] = queryClient
    ? (projectsQuery.data ?? [])
    : fetchedProjects;
```
- When `queryClient` is present, initial mount skips the imperative `refresh()` call and shares TanStack Query's deduplicated `qk.projects()` entry with `AppShell` (1 request instead of 2).
- `updateFetchedProjects` writes to `queryClient.setQueryData<SwitcherProjectRecord[]>(qk.projects(), ...)` when `queryClient` is present, keeping `AppShell` and `Sidebar` synchronized on create/reorder/workspace switch.
- `kb:project-created` / `kb:project-updated` invalidate `qk.projects()` (deduplicated refetch).
- Standalone `Sidebar` tests without `QueryClientProvider` retain the fallback imperative fetch.

## 4. `kanban/web/src/app/AppShell.test.tsx` & `Sidebar.test.tsx`
- Asserts `fetchProjectsForSwitcher` is called exactly once on `AppShell` + `Sidebar` mount.
- Asserts invalidating `qk.projects()` refreshes both `AppShell` cache and `Sidebar` DOM simultaneously.
- Asserts `manifest.json` and `manifest.webmanifest` reference `/favicon.svg` with zero `/favicon.ico` references.
- Asserts standalone `Sidebar` with `QueryClientProvider` shares `['projects']`, refreshes on invalidation, and updates cache on `kb:projects-reordered`.
