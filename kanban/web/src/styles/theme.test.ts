import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const THEME_CSS_PATH = path.resolve(import.meta.dirname, 'theme.css');

function hexToRgb(hex: string): [number, number, number] {
  const cleaned = hex.replace('#', '').trim();
  const num = parseInt(cleaned, 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function relativeLuminance(r: number, g: number, b: number): number {
  const [rs, gs, bs] = [r / 255, g / 255, b / 255].map((c) =>
    c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4),
  );
  return 0.2126 * (rs ?? 0) + 0.7152 * (gs ?? 0) + 0.0722 * (bs ?? 0);
}

function contrastRatio(hex1: string, hex2: string): number {
  const [r1, g1, b1] = hexToRgb(hex1);
  const [r2, g2, b2] = hexToRgb(hex2);
  const l1 = relativeLuminance(r1, g1, b1);
  const l2 = relativeLuminance(r2, g2, b2);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

function parseCssCustomProperties(block: string): Record<string, string> {
  const stripped = block.replace(/\/\*[\s\S]*?\*\//g, '');
  const propRegex = /(--[a-z-]+)\s*:\s*([^;]+);/g;
  const props: Record<string, string> = {};

  let match: RegExpExecArray | null;
  while ((match = propRegex.exec(stripped)) !== null) {
    if (match[1] && match[2]) {
      props[match[1].trim()] = match[2].trim();
    }
  }
  return props;
}

function resolvePropValue(props: Record<string, string>, key: string, depth = 0): string | undefined {
  const raw = props[key];
  if (!raw || depth > 4) return raw;
  const varMatch = /^var\((--[a-z0-9-]+)\)$/.exec(raw.trim());
  if (varMatch?.[1]) {
    return resolvePropValue(props, varMatch[1], depth + 1);
  }
  return raw;
}

function getPairRatio(props: Record<string, string>, fgKey: string, bgKey: string): number {
  const fg = resolvePropValue(props, fgKey);
  const bg = resolvePropValue(props, bgKey);
  if (!fg || !bg) {
    throw new Error(`Missing property for ${fgKey} or ${bgKey}`);
  }
  return contrastRatio(fg, bg);
}

describe('Semantic Theme and Color Contrast (theme.css)', () => {
  const themeCss = fs.readFileSync(THEME_CSS_PATH, 'utf8');

  // Extract :root block
  const rootMatch = /:root\s*\{([^}]*)\}/.exec(themeCss);
  expect(rootMatch).toBeTruthy();
  const lightProps = parseCssCustomProperties(rootMatch?.[1] ?? '');

  // Extract [data-theme="dark"] block
  const darkMatch = /\[data-theme=["']dark["']\]\s*\{([^}]*)\}/.exec(themeCss);
  expect(darkMatch).toBeTruthy();
  const darkProps = parseCssCustomProperties(darkMatch?.[1] ?? '');

  // Extract @media (prefers-color-scheme: dark) block
  const systemDarkMatch =
    /@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root:not\(\[data-theme=["']light["']\]\)\s*\{([^}]*)\}/.exec(
      themeCss,
    );
  expect(systemDarkMatch).toBeTruthy();
  const systemDarkProps = parseCssCustomProperties(systemDarkMatch?.[1] ?? '');

  it('contains hex literals only for color properties in both themes', () => {
    for (const key of Object.keys(lightProps)) {
      if (key.startsWith('--shadow-')) continue;
      const val = resolvePropValue(lightProps, key) ?? '';
      expect(val).toMatch(/^(#[0-9a-fA-F]{6}|rgba?\([^)]+\))$/);
    }
    for (const key of Object.keys(darkProps)) {
      if (key.startsWith('--shadow-')) continue;
      const val = resolvePropValue(darkProps, key) ?? '';
      expect(val).toMatch(/^(#[0-9a-fA-F]{6}|rgba?\([^)]+\))$/);
    }
  });

  it('defines all 6 sticky palette colors in both light and dark themes', () => {
    const requiredStickies = [
      '--sticky-amber',
      '--sticky-mint',
      '--sticky-sky',
      '--sticky-lavender',
      '--sticky-coral',
      '--sticky-slate',
    ];

    for (const sticky of requiredStickies) {
      expect(lightProps[sticky]).toBeDefined();
      expect(darkProps[sticky]).toBeDefined();
    }
  });

  describe('Light theme WCAG contrast ratios', () => {
    it('--fg-primary on --bg-surface >= 7:1', () => {
      const ratio = getPairRatio(lightProps, '--fg-primary', '--bg-surface');
      expect(ratio).toBeGreaterThanOrEqual(7.0);
    });

    it('--fg-secondary on --bg-surface >= 4.5:1', () => {
      const ratio = getPairRatio(lightProps, '--fg-secondary', '--bg-surface');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });

    it('--fg-muted on --bg-surface >= 4.5:1', () => {
      const ratio = getPairRatio(lightProps, '--fg-muted', '--bg-surface');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });

    it('--accent-primary-fg on --accent-primary >= 4.5:1', () => {
      const ratio = getPairRatio(lightProps, '--accent-primary-fg', '--accent-primary');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });

    it('--accent-text on --bg-surface and --bg-canvas >= 4.5:1', () => {
      expect(getPairRatio(lightProps, '--accent-text', '--bg-surface')).toBeGreaterThanOrEqual(4.5);
      expect(getPairRatio(lightProps, '--accent-text', '--bg-canvas')).toBeGreaterThanOrEqual(4.5);
      expect(getPairRatio(lightProps, '--accent-text', '--bg-hover')).toBeGreaterThanOrEqual(4.5);
    });

    it('--warn-fg on --warn-bg >= 4.5:1', () => {
      const ratio = getPairRatio(lightProps, '--warn-fg', '--warn-bg');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });

    it('--danger-fg on --danger-bg >= 4.5:1', () => {
      const ratio = getPairRatio(lightProps, '--danger-fg', '--danger-bg');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });
  });

  describe('Dark theme WCAG contrast ratios', () => {
    it('--fg-primary on --bg-surface >= 7:1', () => {
      const ratio = getPairRatio(darkProps, '--fg-primary', '--bg-surface');
      expect(ratio).toBeGreaterThanOrEqual(7.0);
    });

    it('--fg-secondary on --bg-surface >= 4.5:1', () => {
      const ratio = getPairRatio(darkProps, '--fg-secondary', '--bg-surface');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });

    it('--fg-muted on --bg-surface >= 4.5:1', () => {
      const ratio = getPairRatio(darkProps, '--fg-muted', '--bg-surface');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });

    it('--accent-primary-fg on --accent-primary >= 4.5:1', () => {
      const ratio = getPairRatio(darkProps, '--accent-primary-fg', '--accent-primary');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });

    it('--accent-text on --bg-surface, --bg-canvas, and --bg-hover >= 4.5:1', () => {
      expect(getPairRatio(darkProps, '--accent-text', '--bg-surface')).toBeGreaterThanOrEqual(4.5);
      expect(getPairRatio(darkProps, '--accent-text', '--bg-canvas')).toBeGreaterThanOrEqual(4.5);
      expect(getPairRatio(darkProps, '--accent-text', '--bg-hover')).toBeGreaterThanOrEqual(4.5);
    });

    it('--warn-fg on --warn-bg >= 4.5:1', () => {
      const ratio = getPairRatio(darkProps, '--warn-fg', '--warn-bg');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });

    it('--danger-fg on --danger-bg >= 4.5:1', () => {
      const ratio = getPairRatio(darkProps, '--danger-fg', '--danger-bg');
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    });
  });

  describe('Semantic Priority Tokens & + Workflow Contrast (KAN-928)', () => {
    const levels = ['urgent', 'high', 'medium', 'low'] as const;

    it('declares all --priority-{level}-{fg,bg,border} tokens across :root, [data-theme="dark"], and prefers-color-scheme dark', () => {
      for (const level of levels) {
        for (const role of ['fg', 'bg', 'border'] as const) {
          const token = `--priority-${level}-${role}`;
          expect(lightProps[token]).toBeDefined();
          expect(darkProps[token]).toBeDefined();
          expect(systemDarkProps[token]).toBeDefined();
        }
      }
    });

    it('priority fg/bg tokens meet >= 6.1:1 WCAG AA contrast in Light, Dark, and System Dark', () => {
      for (const level of levels) {
        const fg = `--priority-${level}-fg`;
        const bg = `--priority-${level}-bg`;
        expect(getPairRatio(lightProps, fg, bg)).toBeGreaterThanOrEqual(6.1);
        expect(getPairRatio(darkProps, fg, bg)).toBeGreaterThanOrEqual(6.1);
        expect(getPairRatio(systemDarkProps, fg, bg)).toBeGreaterThanOrEqual(6.1);
      }
    });

    it('+ Workflow button (--fg-primary on --surface-card) meets >= 7.0:1 in Light, Dark, and System Dark', () => {
      expect(getPairRatio(lightProps, '--fg-primary', '--surface-card')).toBeGreaterThanOrEqual(7.0);
      expect(getPairRatio(darkProps, '--fg-primary', '--surface-card')).toBeGreaterThanOrEqual(7.0);
      expect(getPairRatio(systemDarkProps, '--fg-primary', '--surface-card')).toBeGreaterThanOrEqual(7.0);
      expect(getPairRatio(lightProps, '--fg-primary', '--bg-hover')).toBeGreaterThanOrEqual(7.0);
      expect(getPairRatio(darkProps, '--fg-primary', '--bg-hover')).toBeGreaterThanOrEqual(7.0);
      expect(getPairRatio(systemDarkProps, '--fg-primary', '--bg-hover')).toBeGreaterThanOrEqual(7.0);
    });

    it('board.css uses semantic priority tokens and calm soft-WIP surface tint with no hardcoded priority hexes', () => {
      const boardCssPath = path.resolve(import.meta.dirname, '../features/board/board.css');
      const boardCss = fs.readFileSync(boardCssPath, 'utf8');

      const workflowBtnBlock = /\.board-column-add-workflow-btn\s*\{([^}]*)\}/.exec(boardCss)?.[1] ?? '';
      expect(workflowBtnBlock).toContain('background-color: var(--surface-card);');
      expect(workflowBtnBlock).toContain('color: var(--fg-primary);');
      expect(workflowBtnBlock).toContain('border: 1px dashed var(--border-strong);');

      for (const level of levels) {
        const pillBlock =
          new RegExp(`\\.board-card-priority-pill--${level}\\s*\\{([^}]*)\\}`).exec(boardCss)?.[1] ?? '';
        expect(pillBlock).toContain(`var(--priority-${level}-fg)`);
        expect(pillBlock).toContain(`var(--priority-${level}-bg)`);
        expect(pillBlock).toContain(`var(--priority-${level}-border)`);
        expect(pillBlock).not.toMatch(/#[0-9a-fA-F]{3,6}/);
      }

      const softWipBlock = /\.board-column\.board-column--wip-soft\s*\{([^}]*)\}/.exec(boardCss)?.[1] ?? '';
      expect(softWipBlock).toContain(
        'color-mix(in srgb, var(--callout-warning-accent) 6%, var(--surface-card))',
      );
      expect(softWipBlock).toContain('var(--callout-warning-border)');
    });
  });
});
