/**
 * Unit tests for EntityAvatar (KAN-566).
 */

import React from 'react';
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import {
  EntityAvatar,
  deriveEntityLetters,
  deriveEntityTone,
  isSafeEntityIconUrl,
} from './EntityAvatar';

describe('EntityAvatar', () => {
  describe('deriveEntityLetters', () => {
    it('derives first 2 uppercase alphanumeric chars from project identifier', () => {
      expect(deriveEntityLetters('ThumbsUp Kanban', 'KAN')).toBe('KA');
      expect(deriveEntityLetters('Open Issues', 'OI')).toBe('OI');
      expect(deriveEntityLetters('Long Project', 'PIKVMMCP')).toBe('PI');
      expect(deriveEntityLetters('Single Char', 'X')).toBe('X');
      expect(deriveEntityLetters('Hyphenated', 'A-B1')).toBe('AB');
    });

    it('falls back to name when identifier has no alphanumeric characters', () => {
      expect(deriveEntityLetters('General', '')).toBe('GE');
      expect(deriveEntityLetters('Default Workspace', '---')).toBe('DW');
      expect(deriveEntityLetters('General')).toBe('GE');
      expect(deriveEntityLetters('kanban')).toBe('KA');
    });

    it('handles multi-word, single-word, emoji-prefixed, and empty names', () => {
      expect(deriveEntityLetters('Platform Engineering Team')).toBe('PE');
      expect(deriveEntityLetters('core-infra')).toBe('CI');
      expect(deriveEntityLetters('sec_ops')).toBe('SO');
      expect(deriveEntityLetters('👍kanban')).toBe('KA');
      expect(deriveEntityLetters('[👍] Default Workspace')).toBe('DW');
      expect(deriveEntityLetters('[👍]')).toBe('K');
      expect(deriveEntityLetters('')).toBe('K');
      expect(deriveEntityLetters(null)).toBe('K');
      expect(deriveEntityLetters('***')).toBe('K');
    });
  });

  describe('deriveEntityTone', () => {
    it('uses explicit valid tone override 1..6 and ignores out-of-range overrides', () => {
      expect(deriveEntityTone('General', null, 4)).toBe(4);
      expect(deriveEntityTone('General', null, 6)).toBe(6);
      const fallback = deriveEntityTone('General', null, 9);
      expect(fallback).toBe(deriveEntityTone('General'));
      expect(deriveEntityTone('')).toBe(1);
    });

    it('hashes deterministically from identifier when provided, else name', () => {
      const t1 = deriveEntityTone('Any Name', 'KAN');
      const t2 = deriveEntityTone('Other Name', 'KAN');
      expect(t1).toBe(t2);
      expect(t1).toBeGreaterThanOrEqual(1);
      expect(t1).toBeLessThanOrEqual(6);
    });
  });

  describe('isSafeEntityIconUrl', () => {
    it('allows only same-origin relative / paths and non-empty blob: URLs', () => {
      expect(isSafeEntityIconUrl('/api/v1/projects/KAN/icon')).toBe(true);
      expect(isSafeEntityIconUrl('/media/icon.png')).toBe(true);
      expect(isSafeEntityIconUrl('blob:http://127.0.0.1:4173/1234-5678')).toBe(true);
    });

    it('rejects javascript:, data:, http:, https:, //, /\\, empty, padded, and control-char URLs', () => {
      expect(isSafeEntityIconUrl(null)).toBe(false);
      expect(isSafeEntityIconUrl(undefined)).toBe(false);
      expect(isSafeEntityIconUrl('')).toBe(false);
      expect(isSafeEntityIconUrl('blob:')).toBe(false);
      expect(isSafeEntityIconUrl('javascript:alert(1)')).toBe(false);
      expect(isSafeEntityIconUrl('data:image/svg+xml,<svg/>')).toBe(false);
      expect(isSafeEntityIconUrl('https://evil.example/icon.png')).toBe(false);
      expect(isSafeEntityIconUrl('http://evil.example/icon.png')).toBe(false);
      expect(isSafeEntityIconUrl('//evil.example/icon.png')).toBe(false);
      expect(isSafeEntityIconUrl('/\\evil.example/icon.png')).toBe(false);
      expect(isSafeEntityIconUrl(' /api/v1/icon')).toBe(false);
      expect(isSafeEntityIconUrl('/api/v1/icon\n')).toBe(false);
    });
  });

  describe('Rendering modes, sizes, shapes, and accessibility', () => {
    it('renders KA for identifier="KAN" and GE for name="General" with zero inline styles', () => {
      const { rerender } = render(<EntityAvatar name="ThumbsUp Kanban" identifier="KAN" />);
      const kanBadge = screen.getByTestId('entity-avatar');
      expect(kanBadge.textContent).toBe('KA');
      expect(kanBadge.getAttribute('style')).toBeNull();
      expect(kanBadge.getAttribute('aria-hidden')).toBe('true');
      expect(kanBadge.getAttribute('data-icon-mode')).toBe('letters');

      rerender(<EntityAvatar name="General" />);
      const genBadge = screen.getByTestId('entity-avatar');
      expect(genBadge.textContent).toBe('GE');
    });

    it('renders emoji mode as a safe text node and sets accessible role when decorative=false', () => {
      render(
        <EntityAvatar
          name="Security Vault"
          identifier="SEC"
          iconType="emoji"
          iconEmoji="🛡️"
          size="xl"
          shape="circle"
          decorative={false}
          className="extra-cls"
        />,
      );
      const avatar = screen.getByRole('img', { name: 'Security Vault' });
      expect(avatar.textContent).toBe('🛡️');
      expect(avatar.className).toContain('entity-avatar--xl');
      expect(avatar.className).toContain('entity-avatar--circle');
      expect(avatar.className).toContain('entity-avatar--media');
      expect(avatar.className).toContain('extra-cls');
      expect(avatar.getAttribute('data-icon-mode')).toBe('emoji');
    });

    it('falls back to letters when emoji mode has empty emoji', () => {
      render(
        <EntityAvatar
          name="General"
          iconType="emoji"
          iconEmoji="   "
          size="xs"
          shape="square"
        />,
      );
      const avatar = screen.getByTestId('entity-avatar');
      expect(avatar.textContent).toBe('GE');
      expect(avatar.className).toContain('entity-avatar--xs');
      expect(avatar.className).toContain('entity-avatar--square');
      expect(avatar.getAttribute('data-icon-mode')).toBe('letters');
    });

    it('renders allowlisted image and falls back to letters on error, resetting when iconUrl changes', () => {
      const { rerender } = render(
        <EntityAvatar
          name="Alpha Project"
          identifier="ALP"
          iconType="image"
          iconUrl="/api/v1/projects/ALP/icon?v=1"
          decorative={false}
        />,
      );

      const img = screen.getByRole('img', { name: 'Alpha Project' });
      expect(img.tagName).toBe('IMG');
      expect(img.getAttribute('src')).toBe('/api/v1/projects/ALP/icon?v=1');

      // Trigger load failure -> clean fallback to letters monogram "AL"
      fireEvent.error(img);
      const fallback = screen.getByTestId('entity-avatar');
      expect(fallback.getAttribute('data-icon-mode')).toBe('letters');
      expect(fallback.textContent).toBe('AL');

      // Updating iconUrl automatically resets error state without useEffect
      rerender(
        <EntityAvatar
          name="Alpha Project"
          identifier="ALP"
          iconType="image"
          iconUrl="blob:http://localhost/new-icon"
          decorative={true}
        />,
      );
      const container = screen.getByTestId('entity-avatar');
      const nextImg = container.querySelector('img');
      expect(nextImg).not.toBeNull();
      expect(nextImg?.getAttribute('src')).toBe('blob:http://localhost/new-icon');
      expect(nextImg?.getAttribute('alt')).toBe('');
    });

    it('blocks unsafe image URLs and falls back to letters monogram', () => {
      render(
        <EntityAvatar
          name="Malicious Test"
          identifier="MAL"
          iconType="image"
          iconUrl="javascript:alert(1)"
        />,
      );
      const avatar = screen.getByTestId('entity-avatar');
      expect(avatar.querySelector('img')).toBeNull();
      expect(avatar.getAttribute('data-icon-mode')).toBe('letters');
      expect(avatar.textContent).toBe('MA');
    });

    it('handles null iconType gracefully as letters', () => {
      render(<EntityAvatar name="General" iconType={null} size="lg" />);
      const avatar = screen.getByTestId('entity-avatar');
      expect(avatar.className).toContain('entity-avatar--lg');
      expect(avatar.textContent).toBe('GE');
    });
  });
});
