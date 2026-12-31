# Primary Source Excerpts - KAN-942

## 1. AppShell.tsx (L105-L114, L174-L185)
- Splits the collapsed `'Diagnostics'` return in `computeCurrentSection()` into distinct labels:
  - `/admin/link-auditor` -> `'Link Auditor'`
  - `/admin/lemmas` -> `'Security Lemmas'`
  - `/admin/diagnostics` -> `'Diagnostics'`
- Adds issue detail path match before the generic `/issues` fallback so fullscreen issue routes render the issue key (e.g. `KAN-1`) as the terminal breadcrumb item.
- All values flow through `formatDocumentTitle(...)` at `AppShell.tsx:253-264`.

```ts
  if (pathname.includes('/admin/link-auditor')) {
    return 'Link Auditor';
  }
  if (pathname.includes('/admin/lemmas')) {
    return 'Security Lemmas';
  }
  if (pathname.includes('/admin/diagnostics')) {
    return 'Diagnostics';
  }
```

```ts
  const issueDetailMatch = /\/issues\/([A-Z][A-Z0-9]*-\d+)\/?$/.exec(pathname);
  if (issueDetailMatch?.[1]) {
    return issueDetailMatch[1];
  }
```

## 2. DocsCenterPage.tsx (L41-L52, L75)
- Adds `formatDocsChapterTitle(rawTitle)` to strip embedded `👍kanban` brand strings (and `"Welcome to 👍kanban "` / `" with 👍kanban"`) before calling `formatDocumentTitle(...)`.
- `/docs` (`"Welcome to 👍kanban Documentation"`) resolves to `"Documentation - 👍kanban"` (single brand).
- Other chapters (`"Getting Started with 👍kanban"`, `"Comparing 👍kanban against the others"`) resolve to `"Docs - <Title> - 👍kanban"` (single brand).

```ts
export function formatDocsChapterTitle(rawTitle: string): string {
  const withoutBrand = rawTitle
    .replace(/\bWelcome to\s+\u{1F44D}\u{FE0F}?\s*kanban\s+/iu, '')
    .replace(/\s+\bwith\s+\u{1F44D}\u{FE0F}?\s*kanban\b/iu, '')
    .replace(/\s*\u{1F44D}\u{FE0F}?\s*kanban\s*/giu, ' ')
    .replace(/\s{2,}/g, ' ')
    .trim();
  if (!withoutBrand || withoutBrand === 'Documentation') {
    return formatDocumentTitle(['Documentation']);
  }
  return formatDocumentTitle(['Docs', withoutBrand]);
}
```

## 3. routes.tsx (L2201-L2211)
- Updates `FullScreenIssueRoute` only so `document.title` passes through `formatDocumentTitle(...)`.
- With summary: `KAN-999 - Critical Bug Fix - 👍kanban`.
- Without summary: `KAN-42 - 👍kanban`.

```ts
  useEffect(() => {
    if (issueKey) {
      const prevTitle = document.title;
      const cleanSummary = issue?.summary ? stripLeadingThumb(issue.summary) : '';
      document.title = formatDocumentTitle(cleanSummary ? [issueKey, cleanSummary] : [issueKey]);
      return () => {
        document.title = prevTitle;
      };
    }
  }, [issueKey, issue?.summary]);
```
