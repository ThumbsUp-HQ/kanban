# 👍kanban Design Language System

This document defines the canonical UI design language for 👍kanban (`kanban/web/`). Every component, studio, popover, menu, and Markdown surface MUST follow these rules.

## 1. 4-Tier Surface Hierarchy (`src/styles/theme.css`)

All surfaces use semantic tokens declared in `:root`, `[data-theme="dark"]`, and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { ... } }`:

| Tier | Token | Light | Dark | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| Tier 0 | `--surface-canvas` | `#f4f6f9` | `#0d0f13` | Application shell canvas and page backdrop |
| Tier 1 | `--surface-card` | `#ffffff` | `#151820` | Primary cards, panels, dialogs, and editors |
| Tier 2 | `--surface-well` | `#f1f5f9` | `#0f1218` | Recessed inset wells inside cards (code, examples, radiogroups, table headers) |
| Tier 3 | `--surface-overlay` | `#ffffff` | `#1e232e` | Floating menus, popovers, command palette, and switcher dropdowns |

Tier 3 overlays always pair with `--border-overlay` and `--shadow-overlay` for crisp separation in both Light and Dark themes.

## 2. Canonical Typography Tokens (`src/styles/tokens.css`)

- `--type-page-title` (`1.5rem`, weight `700`, line-height `1.25`)
- `--type-section-title` (`1.125rem`, weight `600`, line-height `1.35`)
- `--type-overline` (`0.75rem`, weight `700`, tracking `0.06em`, uppercase)
- `--type-field-label` (`0.875rem`, weight `600`)
- `--type-helper` (`0.75rem`, line-height `1.45`)
- `--type-code-chip` (`0.75rem`, `--font-mono`)

## 3. Guidance Primitives: `<Callout>` vs `<FieldHelpHint>` vs `<AdvancedSection>`

- **`<Callout>` (`components/ui/Callout.tsx`):** Persistent inline guidance, policy notes, air-gap notices, and GFM alerts. Supports 5 semantic variants (`info`, `tip`, `important`, `warning`, `danger`), optional `collapsible` `<details>`/`<summary>`, `compact`, and `actions`.
  - **Security Invariant:** `<Callout>` MUST render with `role="note"` and NEVER `role="alert"` (so `GlobalErrorAlertEnhancer` only attaches 2FA step-up prompts to real transient error alerts).
- **`<FieldHelpHint>` (`components/help/FieldHelpHint.tsx`):** On-demand `?` field popover on `--surface-overlay`. Renders `string[]` valid values as a bulleted `<ul>` list, `Record<string, string>` / object items as a `<dl>`, `example` via `<ExampleSnippet>`, and validates `docHref` against safe relative (`/`, excluding `//` and `/\`) or `https://` URLs.
- **`<AdvancedSection>`:** Collapsible disclosure for low-frequency technical parameters.
- **`<ExampleSnippet>` (`components/ui/ExampleSnippet.tsx`):** Monospace example chip or block on `--surface-well` with optional `inline` mode and `copyable` button (`44px` coarse-pointer hit area).

## 4. Menus, Popovers & GFM Alerts

- **Menus & Popovers:** `CommandPalette`, `Topbar` avatar menu, `InPlaceSwitcherDropdown`, `FieldHelpHint`, and `EmojiHint` render on `--surface-overlay` with `--border-overlay` and `--shadow-overlay`, grouped section headers (`--type-overline`), `44px` coarse-pointer touch targets (`--tap-min`), and `<kbd>` shortcut chips.
- **GFM Alerts (`SafeMarkdownPreview.tsx` & `DocMarkdownViewer.tsx`):** Blockquotes starting with `[!NOTE]`, `[!TIP]`, `[!IMPORTANT]`, `[!WARNING]`, or `[!CAUTION]` render as `<Callout>` (`info`, `tip`, `important`, `warning`, `danger`). Invisible Unicode characters are stripped before marker matching, link syntax such as `[!NOTE]` followed by `(javascript:...)` is rejected, code fences (including 4-backtick nested fences and `~~~` tilde fences) never leak alerts, and HTML comments are stripped.

## 5. Strict CSP (`style-src 'self'`) & WCAG 2.2 AA Contrast

- **Zero Inline Styles:** JSX `style={{...}}` attributes are forbidden. All layout, spacing, and swatch colors live in CSS classes and design tokens.
- **WCAG 2.2 AA Contrast Table (`>= 4.5:1`):**

| Token / Variant | Light FG / BG | Dark FG / BG |
| :--- | :--- | :--- |
| `--fg-muted` / `--surface-well` | `#525866` on `#f1f5f9` (>= 6.3:1) | `#94a3b8` on `#0f1218` (>= 6.8:1) |
| `--badge-fg` / `--surface-card` | `#1d4ed8` on `#ffffff` (>= 5.18:1) | `#93c5fd` on `#151820` (>= 8.5:1) |
| `info` Callout | `#1e3a8a` on `#eff6ff` (>= 9.5:1) | `#dbeafe` on `rgba(59,130,246,0.14)` (>= 10:1) |
| `tip` Callout | `#064e3b` on `#ecfdf5` (>= 9.2:1) | `#d1fae5` on `rgba(16,185,129,0.14)` (>= 10:1) |
| `important` Callout | `#4c1d95` on `#f5f3ff` (>= 9.4:1) | `#ede9fe` on `rgba(139,92,246,0.15)` (>= 10:1) |
| `warning` Callout | `#78350f` on `#fffbeb` (>= 8.3:1) | `#fef3c7` on `rgba(245,158,11,0.14)` (>= 11:1) |
| `danger` Callout | `#881337` on `#fff1f2` (>= 8.9:1) | `#ffe4e6` on `rgba(244,63,94,0.14)` (>= 10:1) |
