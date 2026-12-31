import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const SRC_DIR = path.resolve(import.meta.dirname, '../..');
const STYLES_DIR = path.resolve(import.meta.dirname, '..');

function getCanonicalTokens(): Set<string> {
  const tokenSet = new Set<string>();
  const styleFiles = ['theme.css', 'tokens.css', 'spacing.css', 'fonts.css', 'base.css'];
  for (const file of styleFiles) {
    const filePath = path.join(STYLES_DIR, file);
    if (fs.existsSync(filePath)) {
      const content = fs.readFileSync(filePath, 'utf8');
      const matches = content.matchAll(/(--[a-zA-Z0-9_-]+)\s*:/g);
      for (const match of matches) {
        if (match[1]) {
          tokenSet.add(match[1]);
        }
      }
    }
  }
  return tokenSet;
}

function getAllCssFiles(dir: string): string[] {
  let results: string[] = [];
  const entries = fs.readdirSync(dir, { withFileTypes: true });
  for (const entry of entries) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name !== 'node_modules' && entry.name !== 'dist' && entry.name !== '.git') {
        results = results.concat(getAllCssFiles(fullPath));
      }
    } else if (entry.isFile() && entry.name.endsWith('.css')) {
      results.push(fullPath);
    }
  }
  return results;
}

describe('CSS Tokens & Contrast Audit Gate (KANBA-190)', () => {
  const canonicalTokens = getCanonicalTokens();
  const allCssFiles = getAllCssFiles(SRC_DIR);

  it('verifies 100% of var(--*) usages across all CSS files resolve to canonical tokens', () => {
    const undefinedUsages: { file: string; token: string }[] = [];
    const varRegex = /var\(\s*(--[a-zA-Z0-9_-]+)/g;

    for (const cssFile of allCssFiles) {
      const relPath = path.relative(SRC_DIR, cssFile);
      const content = fs.readFileSync(cssFile, 'utf8');
      const matches = content.matchAll(varRegex);
      for (const match of matches) {
        const tokenName = match[1];
        if (tokenName && !canonicalTokens.has(tokenName)) {
          undefinedUsages.push({ file: relPath, token: tokenName });
        }
      }
    }

    expect(
      undefinedUsages,
      `Found ${String(undefinedUsages.length)} undefined CSS variables across codebase:\n` +
        undefinedUsages.map((u) => `  ${u.file}: var(${u.token})`).join('\n')
    ).toEqual([]);
  });

  it('verifies all static auth-* classes in AuthStudioPage.tsx and AuthCardEditorDrawer.tsx exist in adminAuth.css', () => {
    const adminAuthCssPath = path.join(SRC_DIR, 'features/admin-auth/adminAuth.css');
    expect(fs.existsSync(adminAuthCssPath)).toBe(true);
    const adminAuthCss = fs.readFileSync(adminAuthCssPath, 'utf8');

    const definedClasses = new Set<string>();
    for (const m of adminAuthCss.matchAll(/\.([a-zA-Z0-9_-]+)/g)) {
      if (m[1]) {
        definedClasses.add(m[1]);
      }
    }

    const tsxFiles = [
      path.join(SRC_DIR, 'features/admin-auth/AuthStudioPage.tsx'),
      path.join(SRC_DIR, 'features/admin-auth/AuthCardEditorDrawer.tsx')
    ];

    const usedAuthClasses = new Set<string>();
    for (const tsxFile of tsxFiles) {
      if (fs.existsSync(tsxFile)) {
        const content = fs.readFileSync(tsxFile, 'utf8');
        for (const m of content.matchAll(/className=(?:\{`([^`]+)`\}|"([^"]+)")/g)) {
          const raw = m[1] ?? m[2] ?? '';
          const parts = raw.replace(/\$\{[^}]+\}/g, ' ').split(/\s+/);
          for (const p of parts) {
            if (p.startsWith('auth-')) {
              usedAuthClasses.add(p);
            }
          }
        }
      }
    }

    const missingClasses: string[] = [];
    for (const cls of usedAuthClasses) {
      if (!definedClasses.has(cls)) {
        missingClasses.push(cls);
      }
    }

    expect(
      missingClasses,
      `Missing auth-* classes in adminAuth.css:\n${missingClasses.join('\n')}`
    ).toEqual([]);
  });

  it('verifies base.css defines color-scheme and button/input/select/textarea color inheritance', () => {
    const baseCssPath = path.join(STYLES_DIR, 'base.css');
    expect(fs.existsSync(baseCssPath)).toBe(true);
    const baseCss = fs.readFileSync(baseCssPath, 'utf8');

    expect(baseCss).toContain('color-scheme: light');
    expect(baseCss).toContain('color-scheme: dark');
    expect(baseCss).toMatch(/button,\s*input,\s*select,\s*textarea\s*\{[^}]*color:\s*inherit/);
    expect(baseCss).toMatch(/button,\s*input,\s*select,\s*textarea\s*\{[^}]*font-family:\s*inherit/);
  });

  it('ensures simulated undefined token reference is caught by audit scanner', () => {
    const sampleInvalidCss = '.bad-class { color: var(--fg-default); background: var(--bg-surface-elevated); }';
    const foundTokens: string[] = [];
    const varRegex = /var\(\s*(--[a-zA-Z0-9_-]+)/g;
    for (const m of sampleInvalidCss.matchAll(varRegex)) {
      if (m[1] && !canonicalTokens.has(m[1])) {
        foundTokens.push(m[1]);
      }
    }
    expect(foundTokens).toContain('--fg-default');
    expect(foundTokens).toContain('--bg-surface-elevated');
  });

  it('verifies mobile media query rules (font-size: 16px, 100dvh, max-height: calc(100dvh - ...), --tap-min: 44px)', () => {
    const baseCss = fs.readFileSync(path.join(STYLES_DIR, 'base.css'), 'utf8');
    expect(baseCss).toContain('font-size: 16px');
    expect(baseCss).toContain('@media (max-width: 767px), (pointer: coarse)');

    const topbarCss = fs.readFileSync(path.join(SRC_DIR, 'app/Topbar.css'), 'utf8');
    expect(topbarCss).toContain('max-height: calc(100dvh - var(--topbar-h, 52px) - 16px)');
    expect(topbarCss).toContain('overflow-y: auto');
    expect(topbarCss).toContain('min-width: 44px');
    expect(topbarCss).toContain('min-height: 44px');

    const notifCss = fs.readFileSync(path.join(SRC_DIR, 'features/notifications/NotificationsBell.css'), 'utf8');
    expect(notifCss).toContain('max-height: calc(100dvh - var(--topbar-h, 52px) - 16px)');
    expect(notifCss).toContain('width: min(360px, calc(100vw - 24px))');
    expect(notifCss).toContain('min-width: 44px');
    expect(notifCss).toContain('min-height: 44px');

    const commandPaletteCss = fs.readFileSync(path.join(SRC_DIR, 'app/CommandPalette.css'), 'utf8');
    expect(commandPaletteCss).toContain('min-width: 44px');
    expect(commandPaletteCss).toContain('min-height: 44px');
    expect(commandPaletteCss).toContain('max-height: calc(100dvh - 32px)');
    expect(commandPaletteCss).toContain('font-size: 16px');
  });

  it('verifies DocsWorkspaceView mobile drawers do not overlap kb-topbar and expose action buttons under coarse pointer', () => {
    const docsCss = fs.readFileSync(path.join(SRC_DIR, 'features/docs/DocsWorkspaceView.css'), 'utf8');
    expect(docsCss).toContain('top: var(--topbar-h, 52px)');
    expect(docsCss).toContain('height: calc(100dvh - var(--topbar-h, 52px))');
    expect(docsCss).toContain('.docs-tree-item__action-btn');
    expect(docsCss).toContain('min-width: 44px');
    expect(docsCss).toContain('min-height: 44px');
    expect(docsCss).toContain('@media (pointer: coarse)');
  });

  it('verifies desktop board vertical and horizontal flex containment and scroll rules (KAN-380)', () => {
    const appShellCss = fs.readFileSync(path.join(SRC_DIR, 'app/AppShell.css'), 'utf8');
    expect(appShellCss).toContain('grid-template-columns: auto minmax(0, 1fr);');
    expect(appShellCss).toMatch(/\.kb-main-canvas\s*\{[^}]*min-width:\s*0;/);
    expect(appShellCss).toMatch(/\.kb-main-canvas\s*\{[^}]*min-height:\s*0;/);

    const boardCss = fs.readFileSync(path.join(SRC_DIR, 'features/board/board.css'), 'utf8');
    expect(boardCss).toContain('.kb-main-canvas:has(.board-canvas) > [data-testid="route-placeholder"]');
    expect(boardCss).toContain('.issues-workspace:has(.board-canvas)');
    expect(boardCss).toContain('.issues-workspace-route:has(.board-canvas)');
    expect(boardCss).toContain('overscroll-behavior-y: contain;');

    // Verify .board-canvas flex containment
    expect(boardCss).toMatch(/\.board-canvas\s*\{[^}]*flex:\s*1 1 0%;/);
    expect(boardCss).toMatch(/\.board-canvas\s*\{[^}]*min-height:\s*0;/);
    expect(boardCss).toMatch(/\.board-canvas\s*\{[^}]*min-width:\s*0;/);

    // Verify .board-lanes flex and scroll containment
    expect(boardCss).toMatch(/\.board-lanes\s*\{[^}]*flex:\s*1 1 0%;/);
    expect(boardCss).toMatch(/\.board-lanes\s*\{[^}]*overflow-x:\s*auto;/);
    expect(boardCss).toMatch(/\.board-lanes\s*\{[^}]*overflow-y:\s*hidden;/);

    // Verify .board-column height containment
    expect(boardCss).toMatch(/\.board-column\s*\{[^}]*min-height:\s*0;/);
    expect(boardCss).toMatch(/\.board-column\s*\{[^}]*height:\s*100%;/);
    expect(boardCss).toMatch(/\.board-column\s*\{[^}]*max-height:\s*100%;/);

    // Verify .board-column-scroll-area flex, vertical scroll containment, and hover headroom (KAN-581)
    expect(boardCss).toMatch(/\.board-column-scroll-area\s*\{[^}]*flex:\s*1 1 0%;/);
    expect(boardCss).toMatch(/\.board-column-scroll-area\s*\{[^}]*overflow-y:\s*auto;/);
    expect(boardCss).toMatch(/\.board-column-scroll-area\s*\{[^}]*overflow-x:\s*hidden;/);
    expect(boardCss).toMatch(/\.board-column-scroll-area\s*\{[^}]*padding-top:\s*2px;/);
    expect(boardCss).toMatch(/\.board-column-scroll-area\s*\{[^}]*scroll-padding-top:\s*6px;/);
    expect(boardCss).toContain('@keyframes kb-board-card-flip-y-reverse');
    expect(boardCss).toContain('.board-card--flipping-reverse');

    const filterBulkCss = fs.readFileSync(path.join(SRC_DIR, 'features/views/filterBulk.css'), 'utf8');
    expect(filterBulkCss).toContain('.issues-workspace-route:has(.swimlane-board-grid)');
    expect(filterBulkCss).toMatch(/\.swimlane-board-grid\s*\{[^}]*min-width:\s*0;/);
    expect(filterBulkCss).toMatch(/\.swimlane-board-grid\s*\{[^}]*overflow-x:\s*auto;/);
  });

  it('verifies KAN-582 settings table scoping, data-label guards, workflow-state-badge isolation, and zero inline styles', () => {
    const projSettingsCss = fs.readFileSync(
      path.join(SRC_DIR, 'features/settings/ProjectSettingsPage.css'),
      'utf8',
    );
    expect(projSettingsCss).toContain('.kb-settings-container .kb-table:not(.ProseMirror table)');
    expect(projSettingsCss).toContain('.kb-settings-container .kb-table td:not([data-label])::before');
    expect(projSettingsCss).toContain('.kb-settings-container .kb-table td[colspan]::before');

    const wsSettingsCss = fs.readFileSync(
      path.join(SRC_DIR, 'features/settings/WorkspaceSettingsPage.css'),
      'utf8',
    );
    expect(wsSettingsCss).toContain(
      '.kb-workspace-settings-container .kb-table:not(.ProseMirror table)',
    );
    expect(wsSettingsCss).toContain(
      '.kb-workspace-settings-container .kb-table td:not([data-label])::before',
    );

    const workflowsCss = fs.readFileSync(
      path.join(SRC_DIR, 'features/workflows/workflows.css'),
      'utf8',
    );
    expect(workflowsCss).toContain('.workflow-state-badge');
    expect(workflowsCss).not.toMatch(/(^|\s)\.state-badge\s*\{/);

    for (const relTsx of [
      'features/admin-agents/AgentStudioPage.tsx',
      'features/workflows/WorkflowStudioPage.tsx',
      'features/settings/WorkspaceSettingsPage.tsx',
      'features/settings/ProjectSettingsPage.tsx',
      'components/emoji/SingleEmojiPicker.tsx',
      'components/ui/Callout.tsx',
      'components/ui/ExampleSnippet.tsx',
      'dev/TokenStory.tsx',
      'features/admin-auth/AuthStudioPage.tsx',
      'features/workflows/DefaultWorkflowHooksStudio.tsx',
      'features/standalone/StandaloneStatusPanel.tsx',
    ]) {
      const tsx = fs.readFileSync(path.join(SRC_DIR, relTsx), 'utf8');
      expect(tsx, `${relTsx} must not contain CSP-violating inline style={{}}`).not.toContain(
        'style={{',
      );
    }
  });

  it('verifies KAN-929 Cycles/Modules WCAG AA status pills, Active pill, date alignment, disabled button tokens, and inline link class', () => {
    const appShellCss = fs.readFileSync(path.join(SRC_DIR, 'app/AppShell.css'), 'utf8');

    // No hardcoded low-contrast hex colors in status pill rules
    const statusPillStart = appShellCss.indexOf('.kb-status-pill {');
    const statusPillEnd = appShellCss.indexOf('.kb-modal-backdrop {', statusPillStart);
    expect(statusPillStart).toBeGreaterThan(-1);
    expect(statusPillEnd).toBeGreaterThan(statusPillStart);
    const statusPillCss = appShellCss.slice(statusPillStart, statusPillEnd);
    for (const badHex of ['#0284c7', '#ca8a04', '#16a34a', '#64748b', '#9333ea']) {
      expect(statusPillCss, `Status pill rules must not hardcode ${badHex}`).not.toContain(badHex);
    }

    // .kb-status-pill prevents wrapping
    expect(statusPillCss).toMatch(/\.kb-status-pill\s*\{[^}]*white-space:\s*nowrap;/);

    // Semantic tokens for all pill states including missing Active
    expect(statusPillCss).toMatch(
      /\.kb-status-pill--upcoming,\s*\.kb-status-pill--planned\s*\{[^}]*var\(--state-unstarted-bg\)[^}]*var\(--state-unstarted-fg\)[^}]*var\(--state-unstarted-border\)/s,
    );
    expect(statusPillCss).toMatch(
      /\.kb-status-pill--in-progress,\s*\.kb-status-pill--in_progress\s*\{[^}]*var\(--state-started-bg\)[^}]*var\(--state-started-fg\)[^}]*var\(--state-started-border\)/s,
    );
    expect(statusPillCss).toMatch(
      /\.kb-status-pill--active,\s*\.kb-status-pill--completed\s*\{[^}]*var\(--state-completed-bg\)[^}]*var\(--state-completed-fg\)[^}]*var\(--state-completed-border\)/s,
    );
    expect(statusPillCss).toMatch(
      /\.kb-status-pill--cancelled\s*\{[^}]*var\(--state-cancelled-bg\)[^}]*var\(--state-cancelled-fg\)[^}]*var\(--state-cancelled-border\)/s,
    );
    expect(statusPillCss).toMatch(
      /\.kb-status-pill--paused\s*\{[^}]*var\(--state-backlog-bg\)[^}]*var\(--state-backlog-fg\)[^}]*var\(--state-backlog-border\)/s,
    );
    expect(statusPillCss).toMatch(
      /\.kb-status-pill--backlog\s*\{[^}]*var\(--role-admin-bg\)[^}]*var\(--role-admin-fg\)[^}]*var\(--role-admin-border\)/s,
    );

    // Disabled primary button uses muted tokens
    expect(appShellCss).toMatch(
      /\.kb-btn-primary:disabled\s*\{[^}]*background:\s*var\(--surface-well\);[^}]*color:\s*var\(--fg-muted\);/s,
    );

    // Date and inline action link wrapping + tabular numerals
    expect(appShellCss).toMatch(
      /\.kb-inline-action-link\s*\{[^}]*white-space:\s*nowrap;[^}]*font-variant-numeric:\s*tabular-nums;/s,
    );
    expect(appShellCss).toMatch(
      /\.kb-cycle-dates,\s*\.kb-module-dates\s*\{[^}]*white-space:\s*nowrap;[^}]*font-variant-numeric:\s*tabular-nums;/s,
    );

    // Cycle item spacing and wrap
    expect(appShellCss).toMatch(
      /\.kb-cycle-item,\s*\.kb-module-item\s*\{[^}]*gap:\s*var\(--space-3\);[^}]*flex-wrap:\s*wrap;/s,
    );

    // Desktop form row bottom alignment (exclude mobile @media stack override)
    // Scoped selector beats ProjectSettingsPage.css global .kb-form-row { align-items: center }
    expect(appShellCss).toMatch(
      /\.kb-cycles-create-form\s+\.kb-form-row,\s*\.kb-modules-create-form\s+\.kb-form-row\s*\{[^}]*align-items:\s*flex-end;/s,
    );
    const formRowBlocks = [...appShellCss.matchAll(/\.kb-form-row\s*\{([^}]*)\}/g)]
      .map((match) => match[1] ?? '')
      .filter((body) => !body.includes('flex-direction: column'));
    expect(formRowBlocks.length).toBeGreaterThanOrEqual(2);
    for (const body of formRowBlocks) {
      expect(body).not.toContain('align-items: center');
      expect(body).toContain('align-items: flex-end');
    }

    // Inline styles replaced with .kb-inline-action-link and .kb-modal-* in Cycles/Modules views
    const routesTsx = fs.readFileSync(path.join(SRC_DIR, 'app/routes.tsx'), 'utf8');
    expect(routesTsx).not.toContain('style={{ marginRight: 8, fontSize: 13 }}');
    expect(routesTsx).toContain('className="kb-inline-action-link"');
    const cyclesStart = routesTsx.indexOf('data-testid="project-cycles-view"');
    const modulesEnd = routesTsx.indexOf('data-testid="project-modules-view"', cyclesStart);
    expect(cyclesStart).toBeGreaterThan(-1);
    expect(modulesEnd).toBeGreaterThan(cyclesStart);
    expect(routesTsx.slice(cyclesStart, modulesEnd)).not.toContain('style={{');

    // Widen banned-hex guard across ALL app stylesheets under kanban/web/src/
    const bannedGlobalHits: string[] = [];
    for (const cssFile of allCssFiles) {
      const relPath = path.relative(SRC_DIR, cssFile);
      const cssContent = fs.readFileSync(cssFile, 'utf8').toLowerCase();
      for (const badHex of ['#ca8a04', '#0284c7']) {
        if (cssContent.includes(badHex)) {
          bannedGlobalHits.push(`${relPath}: ${badHex}`);
        }
      }
    }
    expect(
      bannedGlobalHits,
      `Found banned low-contrast hexes in app stylesheets:\n${bannedGlobalHits.join('\n')}`,
    ).toEqual([]);
  });

  it('programmatically verifies WCAG 2.2 AA (>= 4.5:1) contrast for all 6 KAN-929 status pills and disabled primary button across Light, Dark, and System Dark', () => {
    const themeCss = fs
      .readFileSync(path.join(STYLES_DIR, 'theme.css'), 'utf8')
      .replace(/\/\*[\s\S]*?\*\//g, '');

    function extractBlockVars(css: string, headerPattern: RegExp): Record<string, string> {
      const vars: Record<string, string> = {};
      const globalPattern = new RegExp(headerPattern.source, headerPattern.flags.includes('g') ? headerPattern.flags : `${headerPattern.flags}g`);
      for (const match of css.matchAll(globalPattern)) {
        const body = match[1] ?? '';
        for (const decl of body.matchAll(/(--[a-zA-Z0-9_-]+)\s*:\s*([^;]+);/g)) {
          const key = decl[1]?.trim();
          const val = decl[2]?.trim();
          if (key && val) vars[key] = val;
        }
      }
      return vars;
    }

    const lightVars = {
      ...extractBlockVars(themeCss, /(?:^|\n):root\s*\{([^}]*)\}/),
      ...extractBlockVars(themeCss, /(?:^|\n):root:not\(\[hidden\]\)\s*\{([^}]*)\}/),
    };
    const darkVars = {
      ...extractBlockVars(themeCss, /(?:^|\n)\[data-theme=["']dark["']\]\s*\{([^}]*)\}/),
      ...extractBlockVars(themeCss, /(?:^|\n)\[data-theme=["']dark["']\]:not\(\[hidden\]\)\s*\{([^}]*)\}/),
    };
    const systemDarkVars = {
      ...extractBlockVars(
        themeCss,
        /@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root:not\(\[data-theme=["']light["']\]\)\s*\{([^}]*)\}/,
      ),
      ...extractBlockVars(
        themeCss,
        /@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root:not\(\[data-theme=["']light["']\]\):not\(\[hidden\]\)\s*\{([^}]*)\}/,
      ),
    };

    interface Rgba {
      r: number;
      g: number;
      b: number;
      a: number;
    }

    function resolveToken(vars: Record<string, string>, token: string, depth = 0): string {
      expect(depth, `Circular CSS variable reference for ${token}`).toBeLessThan(10);
      const raw = vars[token];
      expect(raw, `Missing token ${token} in theme block`).toBeTruthy();
      const varMatch = /^var\(\s*(--[a-zA-Z0-9_-]+)\s*\)$/.exec(raw ?? '');
      if (varMatch?.[1]) return resolveToken(vars, varMatch[1], depth + 1);
      return raw ?? '';
    }

    function parseColor(input: string): Rgba {
      const hex = /^#([0-9a-f]{6})$/i.exec(input.trim());
      if (hex?.[1]) {
        return {
          r: Number.parseInt(hex[1].slice(0, 2), 16),
          g: Number.parseInt(hex[1].slice(2, 4), 16),
          b: Number.parseInt(hex[1].slice(4, 6), 16),
          a: 1,
        };
      }
      const rgba = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)$/i.exec(
        input.trim(),
      );
      if (rgba) {
        return {
          r: Number(rgba[1]),
          g: Number(rgba[2]),
          b: Number(rgba[3]),
          a: rgba[4] !== undefined ? Number(rgba[4]) : 1,
        };
      }
      throw new Error(`Unsupported color format in theme.css: ${input}`);
    }

    function composite(fg: Rgba, bg: Rgba): Rgba {
      const a = fg.a + bg.a * (1 - fg.a);
      if (a === 0) return { r: 0, g: 0, b: 0, a: 0 };
      return {
        r: Math.round((fg.r * fg.a + bg.r * bg.a * (1 - fg.a)) / a),
        g: Math.round((fg.g * fg.a + bg.g * bg.a * (1 - fg.a)) / a),
        b: Math.round((fg.b * fg.a + bg.b * bg.a * (1 - fg.a)) / a),
        a,
      };
    }

    function relativeLuminance(c: Rgba): number {
      const lin = (channel: number): number => {
        const s = channel / 255;
        return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
      };
      return 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
    }

    function contrastRatio(fg: Rgba, bg: Rgba): number {
      const l1 = relativeLuminance(fg);
      const l2 = relativeLuminance(bg);
      return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    }

    const pairs: { name: string; fgToken: string; bgToken: string; backdropToken: string }[] = [
      { name: 'active', fgToken: '--state-completed-fg', bgToken: '--state-completed-bg', backdropToken: '--surface-card' },
      { name: 'upcoming', fgToken: '--state-unstarted-fg', bgToken: '--state-unstarted-bg', backdropToken: '--surface-card' },
      { name: 'in-progress', fgToken: '--state-started-fg', bgToken: '--state-started-bg', backdropToken: '--surface-card' },
      { name: 'backlog', fgToken: '--role-admin-fg', bgToken: '--role-admin-bg', backdropToken: '--surface-card' },
      { name: 'paused', fgToken: '--state-backlog-fg', bgToken: '--state-backlog-bg', backdropToken: '--surface-card' },
      { name: 'cancelled', fgToken: '--state-cancelled-fg', bgToken: '--state-cancelled-bg', backdropToken: '--surface-card' },
      { name: 'disabled-btn-primary', fgToken: '--fg-muted', bgToken: '--surface-well', backdropToken: '--surface-card' },
    ];

    const themes: { label: string; vars: Record<string, string> }[] = [
      { label: 'light', vars: lightVars },
      { label: 'dark', vars: darkVars },
      { label: 'system-dark', vars: systemDarkVars },
    ];

    for (const theme of themes) {
      for (const pair of pairs) {
        const backdrop = parseColor(resolveToken(theme.vars, pair.backdropToken));
        const bgRaw = parseColor(resolveToken(theme.vars, pair.bgToken));
        const bg = composite(bgRaw, backdrop);
        const fg = composite(parseColor(resolveToken(theme.vars, pair.fgToken)), bg);
        const ratio = contrastRatio(fg, bg);
        expect(
          ratio,
          `${theme.label} ${pair.name} (${pair.fgToken} on ${pair.bgToken}) contrast ${ratio.toFixed(2)}:1 < 4.5:1`,
        ).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it('verifies KAN-931 StateBadge color-mix contrast, Custom Fields semantic active pills, and theme.css dark parity', () => {
    const stateBadgeCss = fs.readFileSync(
      path.join(SRC_DIR, 'components/state/StateBadge.css'),
      'utf8',
    );
    const customStateBlock =
      /\.state-badge--custom\s*\{([^}]*)\}/.exec(stateBadgeCss)?.[1] ?? '';
    expect(customStateBlock).toContain(
      'color: color-mix(in srgb, var(--state-custom-fg) 65%, var(--fg-primary));',
    );
    expect(stateBadgeCss).toMatch(
      /\[data-theme=["']dark["']\]\s+\.state-badge--custom\s*\{[^}]*color-mix\(in srgb, var\(--state-custom-fg\) 65%, var\(--fg-primary\)\)[^}]*color-mix\(in srgb, var\(--state-custom-fg\) 45%, transparent\)[^}]*color-mix\(in srgb, var\(--state-custom-fg\) 16%, transparent\)/s,
    );
    expect(stateBadgeCss).toMatch(
      /@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root:not\(\[data-theme=["']light["']\]\)\s+\.state-badge--custom\s*\{[^}]*color-mix\(in srgb, var\(--state-custom-fg\) 65%, var\(--fg-primary\)\)[^}]*color-mix\(in srgb, var\(--state-custom-fg\) 45%, transparent\)[^}]*color-mix\(in srgb, var\(--state-custom-fg\) 16%, transparent\)/s,
    );

    const customFieldsCss = fs.readFileSync(
      path.join(SRC_DIR, 'features/custom-fields/custom-fields.css'),
      'utf8',
    );
    const approvedChipBlock =
      /\.custom-field-status-chip--approved\s*\{([^}]*)\}/.exec(customFieldsCss)?.[1] ?? '';
    expect(approvedChipBlock).toContain('background-color: var(--bg-success-subtle);');
    expect(approvedChipBlock).toContain('color: var(--text-success);');
    expect(approvedChipBlock).not.toContain('#ecfdf5');

    const activeFilterBlock =
      /\.preset-gallery-filter-btn--active\s*\{([^}]*)\}/.exec(customFieldsCss)?.[1] ?? '';
    expect(activeFilterBlock).toContain('background-color: var(--accent-primary);');
    expect(activeFilterBlock).toContain('color: var(--accent-primary-fg);');
    expect(activeFilterBlock).toContain('border-color: var(--accent-primary);');
    expect(activeFilterBlock).not.toContain('var(--fg-primary)');
    expect(activeFilterBlock).not.toContain('var(--bg-surface)');

    const presetGalleryTsx = fs.readFileSync(
      path.join(SRC_DIR, 'features/custom-fields/PresetGallery.tsx'),
      'utf8',
    );
    expect(presetGalleryTsx).not.toContain('style={{');

    const themeCss = fs.readFileSync(path.join(STYLES_DIR, 'theme.css'), 'utf8');
    const systemDarkMatch =
      /@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root:not\(\[data-theme=["']light["']\]\)\s*\{([^}]*)\}/.exec(
        themeCss,
      );
    expect(systemDarkMatch).toBeTruthy();
    const systemDarkBody = (systemDarkMatch?.[1] ?? '').replace(/\/\*[\s\S]*?\*\//g, '');
    const seen = new Set<string>();
    const duplicates: string[] = [];
    for (const m of systemDarkBody.matchAll(/(--[a-z0-9-]+)\s*:/g)) {
      const prop = m[1];
      if (!prop) continue;
      if (seen.has(prop)) duplicates.push(prop);
      else seen.add(prop);
    }
    expect(duplicates).toEqual([]);
  });

  it('verifies KAN-939 ProjectSettingsPage.css scoped dark inputs, zero !important, semantic danger/warning tokens, mobile save-bar padding, and no duplicate .kb-visually-hidden', () => {
    const projCss = fs.readFileSync(
      path.join(SRC_DIR, 'features/settings/ProjectSettingsPage.css'),
      'utf8',
    );
    const baseCss = fs.readFileSync(path.join(STYLES_DIR, 'base.css'), 'utf8');

    // No !important declarations anywhere in ProjectSettingsPage.css
    expect(projCss).not.toMatch(/!important/i);

    // Unscoped dark element selectors are forbidden; must be prefixed with .kb-settings-container
    expect(projCss).not.toMatch(/\[data-theme=["']dark["']\]\s+(?:input\[type=["'](?:text|number)["']\]|select)\b/);
    expect(projCss).not.toMatch(/:root:not\(\[data-theme=["']light["']\]\)\s+(?:input\[type=["'](?:text|number)["']\]|select)\b/);
    expect(projCss).toContain('[data-theme="dark"] .kb-settings-container input[type="text"]');
    expect(projCss).toContain('[data-theme="dark"] .kb-settings-container input[type="number"]');
    expect(projCss).toContain('[data-theme="dark"] .kb-settings-container select');
    expect(projCss).toContain(':root:not([data-theme="light"]) .kb-settings-container input[type="text"]');
    expect(projCss).toContain(':root:not([data-theme="light"]) .kb-settings-container input[type="number"]');
    expect(projCss).toContain(':root:not([data-theme="light"]) .kb-settings-container select');

    // Raw Danger/Trash dark hexes replaced with canonical semantic tokens
    for (const bannedHex of ['#2a0b12', '#16181d', '#1f232b', '#261604', '#fda4af', '#fef08a', '#fecdd3']) {
      expect(projCss.toLowerCase(), `ProjectSettingsPage.css must not hardcode ${bannedHex}`).not.toContain(bannedHex);
    }
    expect(projCss).toContain('var(--callout-danger-bg)');
    expect(projCss).toContain('var(--callout-danger-border)');
    expect(projCss).toContain('var(--callout-danger-fg)');
    expect(projCss).toContain('var(--callout-warning-bg)');
    expect(projCss).toContain('var(--callout-warning-border)');
    expect(projCss).toContain('var(--callout-warning-fg)');
    expect(projCss).toContain('var(--surface-card)');
    expect(projCss).toContain('var(--surface-well)');

    // Duplicate .kb-visually-hidden removed from ProjectSettingsPage.css and aliased in base.css
    expect(projCss).not.toMatch(/^\.kb-visually-hidden\s*\{/m);
    expect(baseCss).toContain('.kb-visually-hidden');

    // Mobile <=767px bottom clearance for sticky Save bar
    expect(projCss).toContain(
      'padding-bottom: calc(var(--save-bar-h, 72px) + var(--space-4) + env(safe-area-inset-bottom, 0px));',
    );
    const mobile640Match = /@media\s*\(max-width:\s*640px\)\s*\{\s*\.kb-settings-container\s*\{([^}]*)\}/.exec(projCss);
    expect(mobile640Match).toBeTruthy();
    expect(mobile640Match?.[1] ?? '').not.toMatch(/(^|\s)padding\s*:/);
  });

  it('verifies KAN-941 coarse-pointer 44x44px hit rules, desktop search min-width: 240px, and mobile filter collapse', () => {
    const baseCss = fs.readFileSync(path.join(STYLES_DIR, 'base.css'), 'utf8');
    expect(baseCss).toContain('@media (pointer: coarse)');
    for (const selector of [
      '.emoji-hint',
      '.kb-notif-bell-btn',
      '.kb-home-primary-btn',
      '.kb-home-secondary-btn',
      '.auth-checkbox-label',
      '.auth-agent-footer-copy-btn',
    ]) {
      expect(baseCss, `base.css must include ${selector} in coarse-pointer rules`).toContain(selector);
    }
    expect(baseCss).toContain('min-width: var(--tap-min, 44px)');
    expect(baseCss).toContain('min-height: var(--tap-min, 44px)');

    const filterBulkCss = fs.readFileSync(path.join(SRC_DIR, 'features/views/filterBulk.css'), 'utf8');
    expect(filterBulkCss).toMatch(/@media\s*\(min-width:\s*768px\)\s*\{[\s\S]*?min-width:\s*240px;/);
    expect(filterBulkCss).toContain('.filter-mobile-toggle');
    expect(filterBulkCss).toContain('.filter-controls-group:not(.filter-controls-group--mobile-expanded)');

    const navCss = fs.readFileSync(path.join(SRC_DIR, 'features/views/IssueNavigatorBar.css'), 'utf8');
    expect(navCss).toMatch(/@media\s*\(min-width:\s*768px\)\s*\{[\s\S]*?min-width:\s*240px;/);

    const docsCenterTsx = fs.readFileSync(path.join(SRC_DIR, 'features/docs-center/DocsCenterPage.tsx'), 'utf8');
    expect(docsCenterTsx).toContain('const docsSearchId = useId();');
    expect(docsCenterTsx).toContain('id={docsSearchId}');
    expect(docsCenterTsx).toContain('name="docs_search"');
  });
});
