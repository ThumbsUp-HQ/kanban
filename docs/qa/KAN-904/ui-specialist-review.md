Status: APPROVED

# UI Specialist Gate Review - KAN-904

**Ticket:** `KAN-904` - Re-Stage Stage 5 Security & API Reference, Remove Internal QA/Delta Pages from `/docs` & Enforce Prefix-Free 5-Stage Sidebar Cutover
**Reviewer:** `ux-architect` (ArchitectUX)
**Scope:** Visual, structural, responsive, and design-language audit across all 13 Playwright desktop (`1440x900`), tablet (`768x1024`), and mobile (`390x844`) annotated screenshots in `docs/qa/KAN-904/screenshots/`, cross-checked against `DocsCenterPage.tsx`, `DocsCenterPage.css`, `DocMarkdownViewer.tsx`, `HelpDrawer.tsx`, `HelpDrawer.css`, `wikiManifest.ts`, and `docs/DESIGN_LANGUAGE.md`.

---

## 1. Executive Assessment

The `/docs` Offline Center and in-app `?` `HelpDrawer` cutover cleanly enforces the 32-chapter (`Chapter N of 32`) prefix-free 5-stage information architecture across desktop, tablet, and mobile breakpoints:

1. **5-Stage Prefix-Free Sidebar & Stage 5 Cutover:** All numeric/internal chapter prefixes and internal QA/governance delta chapters (`Architecture Delta`, `User Tasks & QA Matrix`, `Clean-DB Testing & Governance Gates`) are purged from `WIKI_CATEGORIES` and `WIKI_CHAPTERS`. Stage 5 (`SECURITY, API & ARCHITECTURE`) renders all 10 prefix-free technical and architectural chapters (`REST API, Webhooks, and OpenAPI Guide` with `[Informational]` pill plus 9 `[Architectural]` chapters from `How Permissions and Database Row-Level Security Work` through `Sandboxed Custom Scripts and JSON Payload Limits`).
2. **Home Hub, 7-Class Link Auditing & Linear Pagination:** `Welcome to 👍kanban Documentation` (`Chapter 1 of 32`) presents a scannable `Choose Your Starting Path` table above the fold, enumerates all 5 stages under `Browse All Guides` (including `7. How Connected Tickets, Docs, and Link Auditing Work - Unified object graph and automated 7-class link auditing.`), and terminates with sidebar-ordered pagination (`Next Chapter -> Getting Started with 👍kanban`).
3. **Plain-English Guide Typography & Diagrams (`Using AI Agents and Runners`):** `Chapter 14 of 32` maintains clear hierarchy across `1440x900`, `768x1024`, and `390x844`, pairing plain-English setup prose with the interactive `MERMAID` control-plane architecture card.
4. **Multi-Hop `SLUG_ALIASES` Resolution in `HelpDrawer`:** Legacy `personal-settings` triggers resolve deterministically across two hops (`personal-settings` -> `studio-configuration-reference` -> `workspace-project-and-admin-settings`, `Chapter 20 of 32`) and scroll directly to `#personal-settings-configuration-table` over a clean blurred `Personal Settings` backdrop with zero error banners, 404/500 alerts, or offline failure toasts.

---

## 2. Per-Screenshot Forensic Inspection (All 13 Artifacts)

### Desktop (`1440x900`)

1. **`desktop-1440x900-home.png`**
   - **Layout & Hierarchy:** 3-column desktop grid (`<aside>` left chapter rail, central prose column, right `ON THIS PAGE` sticky TOC) beneath the sticky `.kb-docs-header` (`👍 Kanban Docs`, `Offline Center` pill, `Search offline docs...` input, `/llms.txt`, and `Copy Agent Prompt`).
   - **Verified Elements:** Metadata row reads `[Informational] * Overview * Overview * All Roles & Stakeholders * Chapter 1 of 32`. H1 (`Prefix-Free Home H1` callout) renders `Welcome to 👍kanban Documentation` with crisp `--fg-primary` contrast. Left sidebar shows the 2x2 category filter (`All` active, `Guides`, `Informational`, `Architectural`), `OVERVIEW`, `GETTING STARTED & SWITCHING` (3 prefix-free chapters), and the top 3 chapters of `BOARDS, SPRINTS & DOCS`. Right `ON THIS PAGE` rail lists `1. Start & Switch` through `5. Under the Hood: Security, API & Internals`. The `Choose Your Starting Path` 3-column table (`If you want to...`, `Start here`, `Time`) has generous vertical padding and legible `2 min` / `5 min` / `10 min` time estimates.

2. **`desktop-1440x900-home-pagination.png`**
   - **Verified Elements:** Bottom of `Home` displays items `3..5` of `4. Self-Hosting, SSO & Admin` and all `1..10` entries under `5. Under the Hood: Security, API & Internals` with inline monospace chips (`/api/docs`, `FORCE RLS`, `404`, `DENY`, `/ws`, `/sse`, `nsjail`). Entry `7` explicitly renders `How Connected Tickets, Docs, and Link Auditing Work - Unified object graph and automated 7-class link auditing.` Below the horizontal rule, the right-aligned pagination card (`Sidebar-Ordered Next Chapter` callout) links to `Next Chapter -> Getting Started with 👍kanban`.

3. **`desktop-1440x900-stage5-sidebar.png`**
   - **Verified Elements:** Main article pane renders Stage 5 chapter `How Permissions and Database Row-Level Security Work` (`Prefix-Free Stage 5 H1` callout) with breadcrumb `[Architectural] * Security, API & Architecture * Row-Level Security & Access * Security Architects & CISOs * Chapter 24 of 32`, `Overview` 5-point invariant list, `Authentication` section heading, and 10-entry `ON THIS PAGE` outline. The left sidebar (`5-Stage Sidebar (Stages 3-5)` callout), scrolled to its bottom boundary, shows prefix-free Stage 5 chapters paired with amber `[Architectural]` badges (`...Security Work` active tail at top, followed by `Network Isolation and STRIDE Threat Model` down to `Sandboxed Custom Scripts and JSON Payload Limits`), confirming internal QA/Delta pages are absent.
   - **Observed Trade-Offs:**
     - Because the `844px`-tall desktop sidebar scroll container was scrolled all the way to `scrollHeight`, the `SECURITY, API & ARCHITECTURE` section header, chapter 1 (`REST API, Webhooks, and OpenAPI Guide`), and the top two lines of active chapter 2 (`How Permissions and Database Row-Level...`) sit above the sidebar's top scroll clip (full simultaneous visibility of the `SECURITY, API & ARCHITECTURE` header plus all 10 chapters is captured in `tablet-768x1024-stage5-drawer.png`). In addition, the injected Playwright callout label `5-Stage Sidebar (Stages 3-5)` sits at `y ~ 28px` and slightly overlaps the `👍 Kanban Docs` logo in the sticky topbar (test-overlay artifact only).
     - In `Overview` item 5 (`5. Monotonic \`CredentialBoundary\` Enforcement:`), `DocMarkdownViewer.tsx` (`renderInlineMarkdown`, lines 88-190) uses a single-pass regex alternation that does not recursively parse inline backticks nested inside `**...**` bold spans, leaving literal ASCII backticks around `` `CredentialBoundary` `` inside `<strong>` whereas standalone `` `FORCE RLS` `` right below it renders as a styled `.kb-doc-inline-code` chip.

4. **`desktop-1440x900-using-ai-agents.png`**
   - **Verified Elements:** Renders `Using AI Agents and Runners` (`Plain-English H1` callout) with metadata `[Guide] * AI & Coding Agents * AI Providers & Runners * Platform Operators & Engineering Leads * Chapter 14 of 32`. Two concise lead paragraphs introduce BYO OpenAI/Gemini and air-gapped local Ollama without jargon, followed by the `MERMAID` architecture diagram container, board preview screenshot, and 13-heading `ON THIS PAGE` rail.
   - **Observed Trade-Off:** Inside the `MERMAID` card, the floating bottom-center zoom/copy control bar (`100%`, `-`, `+`, `Copy`) overlaps the lower edge of the middle two leaf nodes in the wide 4-branch flowchart until the user pans, zooms, or opens fullscreen mode.

5. **`desktop-1440x900-help-drawer-alias.png`**
   - **Verified Elements:** Right-docked `480px` `.kb-help-drawer` (`Ch 20 Resolved via Alias` callout) overlays the authenticated `Personal Settings` screen (`Profile & Timezone`, `Change Password`) over a clean blurred `.kb-help-drawer-backdrop` with zero background error alerts or connection/offline toasts. Multi-hop alias resolution (`personal-settings` -> `studio-configuration-reference` -> `workspace-project-and-admin-settings`) lands on `Workspace, Project, and Admi...` and auto-scrolls `#personal-settings-configuration-table` (`Personal Settings Configuration Table #`, orange callout) to the top of `.kb-help-drawer-body`.
   - **Observed Trade-Offs:** Within the `480px` drawer width, the header title truncates cleanly with an ellipsis (`Workspace, Project, and Admi...`) and the 5-column configuration table displays the first 3 columns (`Field Name`, `What It Controls`, `Allowed Values / Format`) while requiring horizontal table scrolling for `Default` and `Security / Operational Impact`. The injected blue QA callout pill `Ch 20 Resolved via Alias` at `top: 0` covers the top half of the `[Informational]` badge in the drawer header (annotation overlay positioning only).

### Tablet (`768x1024`)

6. **`tablet-768x1024-home.png`**
   - **Verified Elements:** At `768px`, both side rails collapse cleanly into a single-column reading canvas (`max-width: 100vw`, zero horizontal overflow) with a 3-row responsive header: Row 1 holds `👍 Kanban Docs` + `Offline Center` on the left and the `📚 Chapters` button (`min-height: 44px`) on the right; Row 2 spans the full-width `Search offline docs...` input; Row 3 right-aligns `/llms.txt` and `Copy Agent Prompt`. `Welcome to 👍kanban Documentation` (`Chapter 1 of 32`) and all 3 columns of `Choose Your Starting Path` fit comfortably without truncation.

7. **`tablet-768x1024-stage5-drawer.png`**
   - **Verified Elements:** Left slide-over `Chapters` drawer (`Stages 3-5 Drawer (Prefix-Free)` callout) is open over the dimmed/blurred `How Permissions and Database Row-Level Security Work` chapter backdrop with `Chapters` header, `X` close control, and 2x2 filter grid. Because of the `1024px` vertical height, this frame simultaneously proves the tail of Stage 4 (`Environment Variables, Docker Volumes, and Ports Reference` `[Informational]`), the `SECURITY, API & ARCHITECTURE` Stage 5 overline heading, and **all 10 prefix-free Stage 5 chapters** in exact manifest order (`REST API, Webhooks, and OpenAPI Guide` `[Informational]`, active blue-highlighted `How Permissions and Database Row-Level Security Work` `[Architectural]`, `Network Isolation and STRIDE Threat Model`, `Passwordless CI/CD OIDC and Service Authentication`, `How Agent Leases, Workpads, and Secret Scanning Work`, `Multi-Container Architecture and 5-Network Isolation`, `How Connected Tickets, Docs, and Link Auditing Work`, `Real-Time Board Sync and WebSocket Resilience`, `Markdown Sanitization, Paste Protection, and Image Proxy`, and `Sandboxed Custom Scripts and JSON Payload Limits`).

8. **`tablet-768x1024-using-ai-agents.png`**
   - **Verified Elements:** `Using AI Agents and Runners` (`Chapter 14 of 32`) flows comfortably across the `768px` prose width. The `MERMAID` container renders both the center zoom/copy bar and a coarse-pointer `Tap to pan & zoom` affordance pill in the bottom-right corner, with the board preview screenshot cleanly scaled underneath.

9. **`tablet-768x1024-help-drawer-alias.png`**
   - **Verified Elements:** Full-width tablet `HelpDrawer` resolves `personal-settings` via `SLUG_ALIASES` to `Workspace, Project, and Admin Settings Guide` (`Offline Documentation * Chapter 20 of 32` visible in footer) and scrolls directly to `#personal-settings-configuration-table`. At `768px` width, the full untrimmed chapter title and all 5 table columns (`Field Name`, `What It Controls`, `Allowed Values / Format`, `Default`, `Security / Operational Impact`) across `display_name`, `timezone`, `avatar`, `current_password`, `new_password`, `passkeys`, `totp_enabled`, `recovery_codes`, and `linked_identities` fit side-by-side with crisp code-chip styling and zero background error toasts.

### Mobile (`390x844`)

10. **`mobile-390x844-home.png`**
    - **Verified Elements:** Compact `390px` header keeps `👍 Kanban Docs`, `Offline Center`, and the `44px` `📚 Chapters` button aligned on Row 1 without collision, full-width search on Row 2, and `/llms.txt` + `Copy Agent Prompt` pills on Row 3. Metadata wraps cleanly across two lines (`Chapter 1 of 32`), `Welcome to 👍kanban Documentation` wraps cleanly across two lines without glyph clipping, and `Choose Your Starting Path` is properly contained inside an `overflow-x: auto` table wrapper (showing `If you want to...` and the left edge of `Start here` without inducing page-level horizontal scroll).

11. **`mobile-390x844-stage5-drawer.png`**
    - **Verified Elements:** Mobile `Chapters` drawer (`Stages 3-5 Drawer (Prefix-Free)` callout) opens cleanly over the dimmed Stage 5 backdrop, exposing the `Chapters` title, `X` close button, 2x2 filter pills, and prefix-free Stage 5 chapters 2 through 10 (`How Permissions and Database Row-Level Security Work` active at top down to `Sandboxed Custom Scripts and JSON Payload Limits` at bottom) with comfortable multi-line row padding (`>= 44px` vertical tap height per item) and aligned `[Architectural]` pills.
    - **Observed Trade-Off:** On an `844px`-tall viewport, the fixed drawer header + filter grid (~152px) leaves ~692px for the chapter scroll viewport, so scrolling to the bottom fits chapters 2-10 while placing the `SECURITY, API & ARCHITECTURE` header and chapter 1 (`REST API, Webhooks, and OpenAPI Guide`) just above the scroll fold.

12. **`mobile-390x844-using-ai-agents.png`**
    - **Verified Elements:** `Using AI Agents and Runners` (`Chapter 14 of 32`) stacks metadata neatly into 4 readable lines, wraps the H1 onto two balanced lines (`Using AI Agents and` / `Runners`), maintains generous mobile horizontal margins and readable body line-height across both intro paragraphs, and reveals the top header of the `MERMAID` card at the lower fold.

13. **`mobile-390x844-help-drawer-alias.png`**
    - **Verified Elements:** `100vw` mobile `HelpDrawer` resolves `personal-settings` to `Workspace, Project...` (`Chapter 20 of 32`) and scrolls accurately to `#personal-settings-configuration-table` (`Personal Settings Configuration Table #`). The configuration table scrolls horizontally within its own bounded container (`Field Name` and `What It Controls` visible), while the `Setting-by-Setting Technical Paragraphs (Personal Settings)` bullet list below wraps naturally to the `390px` prose column with inline monospace timezone chips (`America/New_York`, `Europe/London`, `Asia/Tokyo`, `UTC`) and zero error/offline toasts.
    - **Observed Trade-Offs:** In the `390px` drawer footer, `Offline Documentation * Chapter 20 of 32` wraps `32` onto a second line adjacent to the `Full Page View` button (partially behind the injected bottom-right QA caption banner). Also, `.kb-help-drawer-close-btn` (`min-width: 32px; min-height: 32px` in `HelpDrawer.css`) is smaller than the `44px` `--tap-min` standard used on `.kb-docs-mobile-chapters-btn`, though separated from `Open in /docs ->` by `0.5rem` gap.

---

## 3. Accessibility, Design Tokens & Touch-Target Summary

- **Surface & Token Compliance:** Surfaces adhere to the canonical hierarchy (`--bg-canvas` / `--bg-surface` / `--bg-surface-raised` / `--bg-hover`), semantic category pills (`[Guide]` green, `[Informational]` blue, `[Architectural]` amber) maintain strong contrast on light surfaces, and zero CSP-violating inline style regressions are visible.
- **Keyboard & Focus Discipline:** Both `DocsCenterPage` mobile chapters drawer (`useFocusTrap` + `Escape` dismiss + trigger focus restoration) and `HelpDrawer` (activeElement save/restore + initial close-button focus + staged anchor scroll settle timers at `50ms..1100ms`) preserve keyboard accessibility.
- **Minor Follow-Up Opportunities (Non-Blocking):**
  1. Allow recursive inline code tokenization inside `**...**` / `*...*` in `DocMarkdownViewer.tsx` (`renderInlineMarkdown`) so constructs like ``**Monotonic `CredentialBoundary` Enforcement:**`` render `<code>` chips rather than literal backticks.
  2. Bump `.kb-help-drawer-close-btn` from `32x32px` to `44x44px` under `@media (pointer: coarse)` to match `.kb-docs-mobile-chapters-btn`.

**Final Verdict:** `APPROVED` for `KAN-904` closure.
