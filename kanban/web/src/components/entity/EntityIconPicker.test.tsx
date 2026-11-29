/**
 * Unit tests for EntityIconPicker (KAN-566).
 */

import React, { useState } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import {
  EntityIconPicker,
  ENTITY_PICKER_EMOJIS,
  isValidSingleEmojiGrapheme,
  validateSingleEmojiGrapheme,
  type EntityIconPickerValue,
} from './EntityIconPicker';

describe('EntityIconPicker', () => {
  const origImage = global.Image;
  const origCreateUrlDesc = Object.getOwnPropertyDescriptor(URL, 'createObjectURL');
  const origRevokeUrlDesc = Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL');

  beforeEach(() => {
    URL.createObjectURL = vi.fn().mockReturnValue('blob:http://localhost/mock-cropped');
    URL.revokeObjectURL = vi.fn();

    class MockImage {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      width = 400;
      height = 400;
      private _src = '';
      get src(): string {
        return this._src;
      }
      set src(val: string) {
        this._src = val;
        setTimeout(() => {
          this.onload?.();
        }, 0);
      }
    }
    global.Image = MockImage as unknown as typeof Image;

    HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue({
      clearRect: vi.fn(),
      drawImage: vi.fn(),
    });
    HTMLCanvasElement.prototype.toBlob = vi
      .fn()
      .mockImplementation((cb: (blob: Blob | null) => void) => {
        cb(new Blob(['png-bytes'], { type: 'image/png' }));
      });
  });

  afterEach(() => {
    global.Image = origImage;
    if (origCreateUrlDesc) {
      Object.defineProperty(URL, 'createObjectURL', origCreateUrlDesc);
    }
    if (origRevokeUrlDesc) {
      Object.defineProperty(URL, 'revokeObjectURL', origRevokeUrlDesc);
    }
    vi.restoreAllMocks();
  });

  describe('isValidSingleEmojiGrapheme', () => {
    it('accepts single emoji grapheme clusters including ZWJ and variation selectors', () => {
      for (const item of ENTITY_PICKER_EMOJIS) {
        expect(isValidSingleEmojiGrapheme(item.emoji)).toBe(true);
      }
      expect(isValidSingleEmojiGrapheme('🦊')).toBe(true);
      expect(isValidSingleEmojiGrapheme('👩‍💻')).toBe(true);
      expect(isValidSingleEmojiGrapheme('🇺🇸')).toBe(true);
    });

    it('rejects empty, ASCII letters/digits/whitespace, multi-emoji, lone surrogates, and BiDi controls', () => {
      expect(isValidSingleEmojiGrapheme('')).toBe(false);
      expect(isValidSingleEmojiGrapheme('abc')).toBe(false);
      expect(isValidSingleEmojiGrapheme('1')).toBe(false);
      expect(isValidSingleEmojiGrapheme('   ')).toBe(false);
      expect(isValidSingleEmojiGrapheme('👍 ')).toBe(false);
      expect(isValidSingleEmojiGrapheme('👍👍')).toBe(false);
      expect(isValidSingleEmojiGrapheme('\uD83D')).toBe(false);
      expect(isValidSingleEmojiGrapheme('\uDC4D')).toBe(false);
      expect(isValidSingleEmojiGrapheme('\u202E👍')).toBe(false);
      expect(isValidSingleEmojiGrapheme('\u0007')).toBe(false);
      expect(isValidSingleEmojiGrapheme('!')).toBe(false);
      expect(validateSingleEmojiGrapheme('👍\u200D👍\u200D👍\u200D👍\u200D👍\u200D👍\u200D👍\u200D👍').ok).toBe(
        false,
      );
    });
  });

  it('supports roving tabindex keyboard navigation across Letters, Emoji, and Picture tabs', () => {
    const onChange = vi.fn();
    render(
      <EntityIconPicker
        entityKind="workspace"
        name="General"
        value={{ iconType: 'letters', iconEmoji: null }}
        onChange={onChange}
      />,
    );

    expect(
      screen.getByText('Default letters used unless you pick an emoji or upload a picture'),
    ).toBeDefined();

    const lettersTab = screen.getByTestId('entity-icon-picker-tab-letters');
    const emojiTab = screen.getByTestId('entity-icon-picker-tab-emoji');
    const pictureTab = screen.getByTestId('entity-icon-picker-tab-picture');

    expect(lettersTab.getAttribute('tabindex')).toBe('0');
    expect(emojiTab.getAttribute('tabindex')).toBe('-1');

    lettersTab.focus();
    fireEvent.keyDown(lettersTab, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(emojiTab);
    expect(screen.getByTestId('entity-icon-picker-panel-emoji')).toBeDefined();

    fireEvent.keyDown(emojiTab, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(pictureTab);
    expect(screen.getByTestId('entity-icon-picker-panel-picture')).toBeDefined();

    fireEvent.keyDown(pictureTab, { key: 'Home' });
    expect(document.activeElement).toBe(lettersTab);
    expect(onChange).toHaveBeenCalledWith({
      iconType: 'letters',
      iconEmoji: null,
      imageBlob: null,
      imageFilename: null,
      previewUrl: null,
    });
  });

  it('filters curated emoji grid, selects emoji, and validates custom emoji input', () => {
    const onChange = vi.fn();
    render(
      <EntityIconPicker
        entityKind="project"
        name="Launch Core"
        identifier="LCH"
        value={{ iconType: 'letters', iconEmoji: null }}
        onChange={onChange}
      />,
    );

    fireEvent.click(screen.getByTestId('entity-icon-picker-tab-emoji'));

    const searchInput = screen.getByTestId('entity-icon-picker-emoji-search');
    fireEvent.change(searchInput, { target: { value: 'rocket' } });
    expect(screen.getByTestId('entity-icon-picker-emoji-option-rocket')).toBeDefined();
    expect(screen.queryByTestId('entity-icon-picker-emoji-option-lock')).toBeNull();

    fireEvent.change(searchInput, { target: { value: 'zzzz-no-match' } });
    expect(screen.getByText('No matching emojis found.')).toBeDefined();

    fireEvent.change(searchInput, { target: { value: '' } });
    fireEvent.click(screen.getByTestId('entity-icon-picker-emoji-option-shield'));
    expect(onChange).toHaveBeenCalledWith({
      iconType: 'emoji',
      iconEmoji: '🛡️',
      imageBlob: null,
      imageFilename: null,
      previewUrl: null,
    });

    // Reject multi-emoji and ASCII inputs with role="alert"
    const customInput = screen.getByTestId('entity-icon-picker-emoji-custom-input');
    fireEvent.change(customInput, { target: { value: '👍👍' } });
    expect(screen.getByRole('alert').textContent).toContain('one emoji grapheme cluster');

    fireEvent.click(screen.getByTestId('entity-icon-picker-emoji-custom-apply'));
    expect(screen.getByRole('alert')).toBeDefined();

    fireEvent.change(customInput, { target: { value: '' } });
    expect(screen.queryByRole('alert')).toBeNull();
    fireEvent.click(screen.getByTestId('entity-icon-picker-emoji-custom-apply'));
    expect(screen.getByRole('alert').textContent).toContain('Enter a single emoji character');

    // Valid custom emoji via Enter key
    fireEvent.change(customInput, { target: { value: '🦊' } });
    expect(screen.queryByRole('alert')).toBeNull();
    fireEvent.keyDown(customInput, { key: 'Enter' });
    expect(onChange).toHaveBeenLastCalledWith({
      iconType: 'emoji',
      iconEmoji: '🦊',
      imageBlob: null,
      imageFilename: null,
      previewUrl: null,
    });
  });

  it('rejects oversized, empty, unsupported, and malicious SVG uploads', async () => {
    const onChange = vi.fn();
    render(
      <EntityIconPicker
        entityKind="project"
        name="Security"
        identifier="SEC"
        value={{ iconType: 'letters', iconEmoji: null }}
        onChange={onChange}
        maxBytes={1024}
      />,
    );

    fireEvent.click(screen.getByTestId('entity-icon-picker-tab-picture'));
    const fileInput = screen.getByTestId<HTMLInputElement>('entity-icon-picker-file-input');

    // Empty file
    const emptyFile = new File([], 'empty.png', { type: 'image/png' });
    fireEvent.change(fileInput, { target: { files: [emptyFile] } });
    expect(await screen.findByRole('alert')).toBeDefined();
    expect(screen.getByRole('alert').textContent).toContain('empty');

    // Oversized file
    const bigFile = new File([new Uint8Array(2048)], 'big.png', { type: 'image/png' });
    fireEvent.change(fileInput, { target: { files: [bigFile] } });
    expect(screen.getByRole('alert').textContent).toContain('exceeds maximum allowed size');

    // Unsupported extension/MIME
    const txtFile = new File(['hello'], 'notes.txt', { type: 'text/plain' });
    fireEvent.change(fileInput, { target: { files: [txtFile] } });
    expect(screen.getByRole('alert').textContent).toContain('Unsupported file format');

    // Malicious/invalid SVG XML rejected by createSafeSvgBlobUrl
    const badSvg = new File(['<svg><unclosed>'], 'broken.svg', { type: 'image/svg+xml' });
    fireEvent.change(fileInput, { target: { files: [badSvg] } });
    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeDefined();
    });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('opens AvatarCropModal for raster PNG and emits 512x512 blob + calls onUploadImage', async () => {
    const onUploadImage = vi.fn().mockResolvedValue('/api/v1/projects/SEC/icon?v=2');
    const onResetImage = vi.fn().mockResolvedValue(undefined);

    function Harness(): React.JSX.Element {
      const [val, setVal] = useState<EntityIconPickerValue>({
        iconType: 'letters',
        iconEmoji: null,
      });
      return (
        <EntityIconPicker
          entityKind="project"
          name="Security"
          identifier="SEC"
          value={val}
          onChange={setVal}
          onUploadImage={onUploadImage}
          onResetImage={onResetImage}
        />
      );
    }

    render(<Harness />);
    fireEvent.click(screen.getByTestId('entity-icon-picker-tab-picture'));

    // Click upload button triggers hidden file input
    const chooseBtn = screen.getByTestId('entity-icon-picker-choose-picture-btn');
    const fileInput = screen.getByTestId('entity-icon-picker-file-input');
    const clickSpy = vi.spyOn(fileInput, 'click');
    fireEvent.click(chooseBtn);
    expect(clickSpy).toHaveBeenCalled();

    const pngFile = new File(['png-content'], 'logo.png', { type: 'image/png' });
    fireEvent.change(fileInput, { target: { files: [pngFile] } });

    expect(await screen.findByTestId('avatar-crop-modal')).toBeDefined();
    expect(screen.getByText('Crop Project Icon')).toBeDefined();

    await waitFor(() => {
      expect(screen.getByTestId('avatar-crop-zoom-value').textContent).toBe('1.0x');
    });

    fireEvent.click(screen.getByTestId('avatar-crop-save-btn'));

    await waitFor(() => {
      expect(onUploadImage).toHaveBeenCalledWith(expect.any(Blob), 'icon.png');
    });
    expect(screen.queryByTestId('avatar-crop-modal')).toBeNull();
    expect(screen.getByTestId('entity-icon-picker-choose-picture-btn').textContent).toBe(
      'Replace picture',
    );

    // Reset to letters triggers onResetImage
    fireEvent.click(screen.getByTestId('entity-icon-picker-reset-letters-btn'));
    await waitFor(() => {
      expect(onResetImage).toHaveBeenCalledTimes(1);
    });
  });

  it('bypasses crop modal for valid SVG and emits sanitized blob preview URL', async () => {
    const onChange = vi.fn();
    const onUploadImage = vi.fn().mockRejectedValue(new Error('Upload endpoint failed'));

    render(
      <EntityIconPicker
        entityKind="workspace"
        name=""
        value={{ iconType: 'letters', iconEmoji: null }}
        onChange={onChange}
        onUploadImage={onUploadImage}
      />,
    );

    fireEvent.click(screen.getByTestId('entity-icon-picker-tab-picture'));
    const fileInput = screen.getByTestId('entity-icon-picker-file-input');

    const validSvg = new File(
      ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/></svg>'],
      'badge.svg',
      { type: 'image/svg+xml' },
    );
    fireEvent.change(fileInput, { target: { files: [validSvg] } });

    await waitFor(() => {
      expect(onChange).toHaveBeenCalledTimes(1);
    });
    const emitted = onChange.mock.calls[0]?.[0] as EntityIconPickerValue;
    expect(emitted.iconType).toBe('image');
    expect(emitted.iconEmoji).toBeNull();
    expect(emitted.imageBlob).toBe(validSvg);
    expect(emitted.imageFilename).toBe('badge.svg');
    expect(emitted.previewUrl).toMatch(/^blob:/);
    expect(screen.queryByTestId('avatar-crop-modal')).toBeNull();
    expect(await screen.findByRole('alert')).toBeDefined();
    expect(screen.getByRole('alert').textContent).toContain('Upload endpoint failed');
  });

  it('handles crop modal cancel and onResetImage errors cleanly', async () => {
    const onResetImage = vi.fn().mockRejectedValue(new Error('Reset failed'));
    const onChange = vi.fn();

    render(
      <EntityIconPicker
        entityKind="workspace"
        name="Ops"
        value={{ iconType: 'image', iconEmoji: null, previewUrl: '/api/v1/ws/icon' }}
        onChange={onChange}
        onResetImage={onResetImage}
      />,
    );

    const fileInput = screen.getByTestId('entity-icon-picker-file-input');
    const jpgFile = new File(['jpg-data'], 'photo.jpg', { type: 'image/jpeg' });
    fireEvent.change(fileInput, { target: { files: [jpgFile] } });

    expect(await screen.findByText('Crop Workspace Icon')).toBeDefined();
    fireEvent.click(screen.getByTestId('avatar-crop-cancel-btn'));
    expect(screen.queryByTestId('avatar-crop-modal')).toBeNull();

    fireEvent.click(screen.getByTestId('entity-icon-picker-reset-letters-btn'));
    expect(await screen.findByRole('alert')).toBeDefined();
    expect(screen.getByRole('alert').textContent).toContain('Reset failed');
  });

  it('covers FileReader fallback, missing createObjectURL fallback, empty file selection, and Intl.Segmenter fallback', async () => {
    const origSegmenter = Intl.Segmenter;
    try {
      (Intl as unknown as { Segmenter: unknown }).Segmenter = undefined;
      expect(isValidSingleEmojiGrapheme('🚀')).toBe(true);
      expect(isValidSingleEmojiGrapheme('👍👍')).toBe(false);
    } finally {
      (Intl as unknown as { Segmenter: unknown }).Segmenter = origSegmenter;
    }

    const savedCreateDesc = Object.getOwnPropertyDescriptor(URL, 'createObjectURL');
    try {
      const onChange = vi.fn();
      const onUploadImage = vi.fn().mockRejectedValue('string-error');
      const onResetImage = vi.fn().mockRejectedValue('reset-string-error');

      render(
        <EntityIconPicker
          entityKind="project"
          name="Fallback Test"
          identifier="FBK"
          value={{ iconType: 'image', iconEmoji: null, previewUrl: '/api/v1/p/icon' }}
          onChange={onChange}
          onUploadImage={onUploadImage}
          onResetImage={onResetImage}
        />,
      );

      const fileInput = screen.getByTestId('entity-icon-picker-file-input');

      // Empty files list is safely ignored
      fireEvent.change(fileInput, { target: { files: [] } });

      // SVG file without .text() method uses FileReader fallback
      const svgWithoutText = new File(
        ['<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>'],
        'fallback.svg',
        { type: 'image/svg+xml' },
      );
      Object.defineProperty(svgWithoutText, 'text', { value: undefined });
      fireEvent.change(fileInput, { target: { files: [svgWithoutText] } });

      expect(await screen.findByRole('alert')).toBeDefined();
      expect(screen.getByRole('alert').textContent).toContain('Failed to upload icon.');

      // Reset failure with non-Error value
      fireEvent.click(screen.getByTestId('entity-icon-picker-reset-letters-btn'));
      await waitFor(() => {
        expect(screen.getByRole('alert').textContent).toContain('Failed to reset icon.');
      });

      // Raster crop save without URL.createObjectURL at save time
      const pngFile = new File(['png'], 'pic.png', { type: 'image/png' });
      fireEvent.change(fileInput, { target: { files: [pngFile] } });
      expect(await screen.findByTestId('avatar-crop-modal')).toBeDefined();
      await waitFor(() => {
        expect(screen.getByTestId('avatar-crop-zoom-value').textContent).toBe('1.0x');
      });
      (URL as unknown as { createObjectURL: unknown }).createObjectURL = undefined;
      fireEvent.click(screen.getByTestId('avatar-crop-save-btn'));
      await waitFor(() => {
        expect(onUploadImage).toHaveBeenCalledTimes(2);
      });
    } finally {
      if (savedCreateDesc) {
        Object.defineProperty(URL, 'createObjectURL', savedCreateDesc);
      }
    }
  });

  it('covers external value sync, disabled state, void onUploadImage, and SVG read rejection', async () => {
    const onChange = vi.fn();
    const onUploadImage = vi.fn().mockResolvedValue(undefined);

    const { rerender } = render(
      <EntityIconPicker
        entityKind="project"
        name="Sync Test"
        identifier="SYN"
        value={{ iconType: 'letters', iconEmoji: null }}
        onChange={onChange}
        onUploadImage={onUploadImage}
      />,
    );

    // External prop switch syncs activeTab to emoji
    rerender(
      <EntityIconPicker
        entityKind="project"
        name="Sync Test"
        identifier="SYN"
        value={{ iconType: 'emoji', iconEmoji: '🚀' }}
        onChange={onChange}
        onUploadImage={onUploadImage}
      />,
    );
    expect(screen.getByTestId('entity-icon-picker-panel-emoji')).toBeDefined();
    // Search by exact emoji glyph
    fireEvent.change(screen.getByTestId('entity-icon-picker-emoji-search'), {
      target: { value: '🚀' },
    });
    expect(screen.getByTestId('entity-icon-picker-emoji-option-rocket')).toBeDefined();

    // External prop switch to image + void upload + SVG read failure
    rerender(
      <EntityIconPicker
        entityKind="project"
        name="Sync Test"
        identifier="SYN"
        value={{ iconType: 'image', iconEmoji: null, previewUrl: null }}
        onChange={onChange}
        onUploadImage={onUploadImage}
      />,
    );

    const fileInput = screen.getByTestId('entity-icon-picker-file-input');
    const rejectingSvg = new File(['<svg/>'], '', { type: 'image/svg+xml' });
    Object.defineProperty(rejectingSvg, 'text', {
      value: vi.fn().mockRejectedValue(new Error('Disk read error')),
    });
    fireEvent.change(fileInput, { target: { files: [rejectingSvg] } });
    expect(await screen.findByRole('alert')).toBeDefined();
    expect(screen.getByRole('alert').textContent).toContain('Disk read error');

    // Valid SVG with void onUploadImage keeps blob URL
    const goodSvg = new File(
      ['<svg xmlns="http://www.w3.org/2000/svg"><circle cx="5" cy="5" r="4"/></svg>'],
      'good.svg',
      { type: 'image/svg+xml' },
    );
    fireEvent.change(fileInput, { target: { files: [goodSvg] } });
    await waitFor(() => {
      expect(onUploadImage).toHaveBeenCalledWith(goodSvg, 'good.svg');
    });

    // Disabled state prevents interactions
    rerender(
      <EntityIconPicker
        entityKind="project"
        name="Sync Test"
        identifier="SYN"
        value={{ iconType: 'letters', iconEmoji: null }}
        onChange={onChange}
        disabled={true}
      />,
    );
    expect(screen.getByTestId<HTMLButtonElement>('entity-icon-picker-tab-letters').disabled).toBe(
      true,
    );
  });
});
