// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect } from 'vitest';
import {
  stripEmptyNamedAnchorsLinear,
  stripHtmlCommentsLinear,
  stripHtmlTagsLinear,
} from './htmlText';

describe('htmlText linear sanitization utilities', () => {
  describe('stripHtmlTagsLinear', () => {
    it('returns strings without < unchanged', () => {
      expect(stripHtmlTagsLinear('Plain text 123')).toBe('Plain text 123');
    });

    it('strips standard and nested bypass tags such as <scr<script>ipt>', () => {
      expect(stripHtmlTagsLinear('<b>Hello</b> <i>World</i>')).toBe('Hello World');
      expect(stripHtmlTagsLinear('<scr<script>ipt>alert(1)</script>')).toBe('alert(1)');
      expect(stripHtmlTagsLinear('<scr<script>x</script>ipt>safe')).toBe('safe');
      expect(stripHtmlTagsLinear('<a<b<c>d>e>tail')).toBe('tail');
    });

    it('preserves prose/math comparisons with < and > while still stripping real and reconstructed tags', () => {
      expect(stripHtmlTagsLinear('Latency < 5ms')).toBe('Latency < 5ms');
      expect(stripHtmlTagsLinear('Latency < 5ms and Throughput > 100')).toBe(
        'Latency < 5ms and Throughput > 100',
      );
      expect(stripHtmlTagsLinear('Latency < 5ms -> Fast')).toBe('Latency < 5ms -> Fast');
      expect(stripHtmlTagsLinear('if a < b && c > d')).toBe('if a < b && c > d');
      expect(stripHtmlTagsLinear('Latency < 5ms and <b>bold</b>')).toBe('Latency < 5ms and bold');
      expect(stripHtmlTagsLinear('5 > 3')).toBe('5 > 3');
      expect(stripHtmlTagsLinear('<<script></script>img src=x>safe')).toBe('safe');
    });

    it('fails closed if multi-pass tag reconstruction exceeds 32 passes', () => {
      const layers = 35;
      const payload = '<'.repeat(layers) + '<b></b>' + 'img src=x>'.repeat(layers) + 'ok';
      const cleaned = stripHtmlTagsLinear(payload);
      expect(cleaned).not.toContain('<img');
      expect(cleaned).not.toContain('<');
      expect(cleaned).not.toContain('>');
    });

    it('respects stripEmptyAngles option', () => {
      expect(stripHtmlTagsLinear('a <> b', { stripEmptyAngles: false })).toBe('a <> b');
      expect(stripHtmlTagsLinear('a <> b')).toBe('a <> b');
      expect(stripHtmlTagsLinear('a <> b', { stripEmptyAngles: true })).toBe('a  b');
    });

    it('handles deep nesting in linear time without backtracking', () => {
      const deep = '<a'.repeat(5000) + '>'.repeat(5000) + 'ok';
      const start = performance.now();
      expect(stripHtmlTagsLinear(deep)).toBe('ok');
      expect(performance.now() - start).toBeLessThan(50);
    });
  });

  describe('stripHtmlCommentsLinear', () => {
    it('returns strings without <!-- unchanged', () => {
      expect(stripHtmlCommentsLinear('No comments here')).toBe('No comments here');
    });

    it('strips both --> and HTML5 --!> comments', () => {
      expect(stripHtmlCommentsLinear('A <!-- secret --> B')).toBe('A  B');
      expect(stripHtmlCommentsLinear('A <!-- secret --!> B')).toBe('A  B');
      expect(stripHtmlCommentsLinear('X <!-- one --!> Y <!-- two --> Z')).toBe('X  Y  Z');
    });

    it('strips reconstructed nested comments via fixpoint passes', () => {
      expect(stripHtmlCommentsLinear('<!<!--x-->-- hidden -->Visible')).toBe('Visible');
      expect(stripHtmlCommentsLinear('<!<!--x--!>-- hidden --!>Visible')).toBe('Visible');
    });

    it('fails closed on unclosed HTML comments and 35-layer nested comment reconstruction', () => {
      expect(stripHtmlCommentsLinear('Safe prefix <!-- unclosed trailing payload')).toBe(
        'Safe prefix ',
      );
      const deepComments =
        'Visible ' + '<!'.repeat(35) + '<!--x-->' + '-- hidden -->'.repeat(35);
      const cleaned = stripHtmlCommentsLinear(deepComments);
      expect(cleaned).toContain('Visible ');
      expect(cleaned).not.toContain('<!--');
      expect(cleaned).not.toContain('hidden');
    });
  });

  describe('stripEmptyNamedAnchorsLinear', () => {
    it('strips empty <a id="..."></a> and <a name="..."></a> tags including whitespace in closing tag', () => {
      expect(stripEmptyNamedAnchorsLinear('<a id="sec-1"></a>Heading')).toBe('Heading');
      expect(stripEmptyNamedAnchorsLinear("<a name='sec-2' > </a >Heading")).toBe('Heading');
      expect(stripEmptyNamedAnchorsLinear('<A ID="upper"></A>Text')).toBe('Text');
    });

    it('strips nested reconstructed empty named anchors and fails closed past 32 layers', () => {
      expect(stripEmptyNamedAnchorsLinear('<a id="outer"><a name="inner"></a></a>Clean')).toBe(
        'Clean',
      );
      const deepAnchors =
        '<a id="x">'.repeat(35) + '</a>'.repeat(35) + 'Clean';
      const cleaned = stripEmptyNamedAnchorsLinear(deepAnchors);
      expect(cleaned).toBe('Clean');
      expect(cleaned).not.toContain('<a');
    });

    it('preserves non-empty links, non-anchor tags, and malformed quotes', () => {
      expect(stripEmptyNamedAnchorsLinear('Plain text')).toBe('Plain text');
      expect(stripEmptyNamedAnchorsLinear('<a href="/docs">Docs</a>')).toBe(
        '<a href="/docs">Docs</a>',
      );
      expect(stripEmptyNamedAnchorsLinear('<a id="sec">Visible</a>')).toBe(
        '<a id="sec">Visible</a>',
      );
      expect(stripEmptyNamedAnchorsLinear('<article>Body</article>')).toBe(
        '<article>Body</article>',
      );
      expect(stripEmptyNamedAnchorsLinear('<a id="mismatched\'></a>')).toBe(
        '<a id="mismatched\'></a>',
      );
      expect(stripEmptyNamedAnchorsLinear('<a id="unclosed></a>')).toBe('<a id="unclosed></a>');
      expect(stripEmptyNamedAnchorsLinear('<a id=unquoted></a>')).toBe('<a id=unquoted></a>');
      expect(stripEmptyNamedAnchorsLinear('<a id="a" class="x"></a>')).toBe(
        '<a id="a" class="x"></a>',
      );
      expect(stripEmptyNamedAnchorsLinear('<a id="a"></a x>')).toBe('<a id="a"></a x>');
      expect(stripEmptyNamedAnchorsLinear('<a id="a"><span></span>')).toBe(
        '<a id="a"><span></span>',
      );
    });
  });
});
