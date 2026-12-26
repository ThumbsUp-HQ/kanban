// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect } from 'vitest';
import { escapeMarkdownAlt, isStandaloneSvgXml } from './markdownPasteUtils';

describe('markdownPasteUtils', () => {
  describe('escapeMarkdownAlt', () => {
    it('leaves safe filenames untouched', () => {
      expect(escapeMarkdownAlt('diagram-v2.png')).toBe('diagram-v2.png');
    });

    it('escapes square brackets and backslashes in a single pass', () => {
      expect(escapeMarkdownAlt('shot[1].png')).toBe('shot\\[1\\].png');
      expect(escapeMarkdownAlt('a\\].png')).toBe('a\\\\\\].png');
      expect(escapeMarkdownAlt('a\\b[c]d\\.svg')).toBe('a\\\\b\\[c\\]d\\\\.svg');
    });
  });

  describe('isStandaloneSvgXml', () => {
    it('accepts valid standalone SVG documents with optional XML header, comments, and DOCTYPE', () => {
      expect(isStandaloneSvgXml('<svg><circle r="5"/></svg>')).toBe(true);
      expect(
        isStandaloneSvgXml('  <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"></svg>  '),
      ).toBe(true);
      expect(
        isStandaloneSvgXml(
          '<?xml version="1.0" encoding="UTF-8"?>\n<!-- c1 --><!-- c2 -->\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n<SVG viewBox="0 0 1 1"></SVG>',
        ),
      ).toBe(true);
      expect(isStandaloneSvgXml('<!doctype svg><svg></svg>')).toBe(true);
      expect(isStandaloneSvgXml('<svg></svg >')).toBe(true);
      expect(
        isStandaloneSvgXml(
          '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n<!-- Generator: Adobe Illustrator 27.0 -->\n<svg viewBox="0 0 10 10"><rect/></svg>\n<!-- Created with Inkscape -->',
        ),
      ).toBe(true);
    });

    it('rejects empty, malformed, non-SVG, internal DTD subset, and unclosed preamble payloads', () => {
      expect(isStandaloneSvgXml('')).toBe(false);
      expect(isStandaloneSvgXml('   ')).toBe(false);
      expect(isStandaloneSvgXml('<div>not svg</div>')).toBe(false);
      expect(isStandaloneSvgXml('<svgx></svg>')).toBe(false);
      expect(isStandaloneSvgXml('<?xmlx version="1.0"?><svg></svg>')).toBe(false);
      expect(isStandaloneSvgXml('<?xml version="1.0"<svg></svg>')).toBe(false);
      expect(isStandaloneSvgXml('<!-- unclosed <svg></svg>')).toBe(false);
      expect(isStandaloneSvgXml('<!doctypehtml><svg></svg>')).toBe(false);
      expect(isStandaloneSvgXml('<!doctype html><svg></svg>')).toBe(false);
      expect(isStandaloneSvgXml('<!doctype svgs><svg></svg>')).toBe(false);
      expect(isStandaloneSvgXml('<!doctype svg unclosed</svg>')).toBe(false);
      expect(
        isStandaloneSvgXml(
          '<!DOCTYPE svg [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]><svg></svg>',
        ),
      ).toBe(false);
      expect(isStandaloneSvgXml('<!-- only comment --></svg>')).toBe(false);
      expect(isStandaloneSvgXml('<svg></svg> -->')).toBe(false);
      expect(isStandaloneSvgXml('<svg></svg> <!-- a --> b -->')).toBe(false);
    });

    it('completes in under 50ms on adversarial ReDoS comment chains', () => {
      const adversarial = '<!--' + '--><!--'.repeat(50000) + '</svg>';
      const start = performance.now();
      expect(isStandaloneSvgXml(adversarial)).toBe(false);
      expect(performance.now() - start).toBeLessThan(50);
    });
  });
});
