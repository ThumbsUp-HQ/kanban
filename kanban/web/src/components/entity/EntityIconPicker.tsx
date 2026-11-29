/**
 * EntityIconPicker Component (KAN-566).
 * Accessible 3-mode icon picker (Letters, Emoji, Picture) for Workspaces and Projects.
 * Enforces strict single-grapheme emoji validation, 2 MiB file size limits,
 * 512x512 raster cropping via AvatarCropModal, and sanitized SVG blob previews.
 * Zero inline styles (strict CSP compliance).
 */

import React, { useEffect, useId, useMemo, useRef, useState, type JSX } from 'react';
import { EntityAvatar, type EntityIconType } from './EntityAvatar';
import { AvatarCropModal } from '../../features/settings/AvatarCropModal';
import { createSafeSvgBlobUrl } from '../../editor/media/safeSvg';
import { handleRovingTablistKeyDown } from '../../utils/rovingTablist';
import './EntityIconPicker.css';

export type { EntityIconType };

export interface EntityIconPickerValue {
  iconType: EntityIconType;
  iconEmoji: string | null;
  imageBlob?: Blob | File | null | undefined;
  imageFilename?: string | null | undefined;
  previewUrl?: string | null | undefined;
}

export interface EntityIconPickerProps {
  entityKind?: 'workspace' | 'project' | undefined;
  name: string;
  identifier?: string | null | undefined;
  value: EntityIconPickerValue;
  onChange: (next: EntityIconPickerValue) => void;
  onUploadImage?: ((file: Blob | File, filename: string) => Promise<string | undefined> | Promise<void>) | undefined;
  onResetImage?: (() => Promise<void>) | undefined;
  maxBytes?: number | undefined;
  disabled?: boolean | undefined;
  className?: string | undefined;
  testId?: string | undefined;
}

export interface EntityPickerEmojiOption {
  readonly id: string;
  readonly emoji: string;
  readonly label: string;
  readonly keywords: readonly string[];
}

export const DEFAULT_ENTITY_ICON_MAX_BYTES = 2 * 1024 * 1024;

export const ENTITY_PICKER_EMOJIS: readonly EntityPickerEmojiOption[] = Object.freeze([
  { id: 'thumbs-up', emoji: '👍', label: 'Thumbs up', keywords: ['thumbs', 'up', 'approve', 'kanban'] },
  { id: 'rocket', emoji: '🚀', label: 'Rocket', keywords: ['rocket', 'launch', 'ship', 'deploy'] },
  { id: 'shield', emoji: '🛡️', label: 'Shield', keywords: ['shield', 'security', 'protect', 'guard'] },
  { id: 'puzzle', emoji: '🧩', label: 'Puzzle', keywords: ['puzzle', 'module', 'plugin', 'component'] },
  { id: 'clipboard', emoji: '📋', label: 'Clipboard', keywords: ['clipboard', 'board', 'tasks', 'issues'] },
  { id: 'construction', emoji: '🏗️', label: 'Architecture', keywords: ['build', 'architecture', 'infra', 'crane'] },
  { id: 'brain', emoji: '🧠', label: 'Brain', keywords: ['brain', 'ai', 'agent', 'intelligence'] },
  { id: 'search', emoji: '🔍', label: 'Magnifier', keywords: ['search', 'audit', 'inspect', 'find'] },
  { id: 'gear', emoji: '⚙️', label: 'Gear', keywords: ['gear', 'settings', 'config', 'ops'] },
  { id: 'package', emoji: '📦', label: 'Package', keywords: ['package', 'release', 'bundle', 'box'] },
  { id: 'target', emoji: '🎯', label: 'Target', keywords: ['target', 'goal', 'milestone', 'focus'] },
  { id: 'bolt', emoji: '⚡', label: 'Lightning', keywords: ['lightning', 'fast', 'spark', 'performance'] },
  { id: 'fire', emoji: '🔥', label: 'Fire', keywords: ['fire', 'hot', 'priority', 'urgent'] },
  { id: 'star', emoji: '🌟', label: 'Star', keywords: ['star', 'feature', 'highlight', 'top'] },
  { id: 'tools', emoji: '🛠️', label: 'Tools', keywords: ['tools', 'hammer', 'wrench', 'build'] },
  { id: 'chart', emoji: '📊', label: 'Analytics', keywords: ['chart', 'analytics', 'metrics', 'data'] },
  { id: 'dividers', emoji: '🗂️', label: 'Dividers', keywords: ['folder', 'docs', 'organize', 'files'] },
  { id: 'lock', emoji: '🔒', label: 'Lock', keywords: ['lock', 'private', 'auth', 'vault'] },
]);

export interface EmojiValidationResult {
  readonly ok: boolean;
  readonly error?: string;
  readonly value?: string;
}

/**
 * Validates that input contains exactly 1 emoji grapheme cluster, 1..32 UTF-8 bytes,
 * and zero ASCII letters/digits/whitespace, lone UTF-16 surrogates, or BiDi/control chars.
 */
export function validateSingleEmojiGrapheme(input: string): EmojiValidationResult {
  if (typeof input !== 'string' || input.length === 0) {
    return { ok: false, error: 'Enter a single emoji character.' };
  }

  for (let i = 0; i < input.length; i++) {
    const code = input.charCodeAt(i);
    if (code <= 0x1f || (code >= 0x7f && code <= 0x9f)) {
      return { ok: false, error: 'Control characters are not allowed.' };
    }
    if (
      code === 0x061c ||
      code === 0x200e ||
      code === 0x200f ||
      (code >= 0x202a && code <= 0x202e) ||
      (code >= 0x2066 && code <= 0x2069)
    ) {
      return { ok: false, error: 'Bidirectional control characters are not allowed.' };
    }
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = input.charCodeAt(i + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) {
        return { ok: false, error: 'Invalid surrogate character sequence.' };
      }
      i += 1;
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      return { ok: false, error: 'Invalid surrogate character sequence.' };
    }
  }

  if (/[A-Za-z0-9\s]/.test(input)) {
    return {
      ok: false,
      error: 'Enter a single emoji only (letters, digits, and whitespace are not allowed).',
    };
  }

  const utf8Bytes = new TextEncoder().encode(input).length;
  if (utf8Bytes < 1 || utf8Bytes > 32) {
    return { ok: false, error: 'Emoji must be between 1 and 32 UTF-8 bytes.' };
  }

  if (typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function') {
    const segmenter = new Intl.Segmenter(undefined, { granularity: 'grapheme' });
    const segments = Array.from(segmenter.segment(input));
    if (segments.length !== 1) {
      return { ok: false, error: 'Enter exactly one emoji grapheme cluster.' };
    }
  } else {
    const codePoints = Array.from(input);
    if (codePoints.length !== 1) {
      return { ok: false, error: 'Enter exactly one emoji grapheme cluster.' };
    }
  }

  if (!/[\p{Extended_Pictographic}\p{Regional_Indicator}]/u.test(input)) {
    return { ok: false, error: 'Enter a valid single emoji character.' };
  }

  return { ok: true, value: input };
}

export function isValidSingleEmojiGrapheme(input: string): boolean {
  return validateSingleEmojiGrapheme(input).ok;
}

const RASTER_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.webp'];
const RASTER_MIMES = new Set(['image/png', 'image/jpeg', 'image/webp']);

function classifyImageFile(file: File): 'svg' | 'raster' | 'unsupported' {
  const mime = file.type.toLowerCase();
  const lowerName = file.name.toLowerCase();
  if (mime === 'image/svg+xml' || lowerName.endsWith('.svg')) {
    return 'svg';
  }
  if (RASTER_MIMES.has(mime) || RASTER_EXTENSIONS.some((ext) => lowerName.endsWith(ext))) {
    return 'raster';
  }
  return 'unsupported';
}

function readFileAsText(file: Blob): Promise<string> {
  if (typeof file.text === 'function') {
    return file.text();
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      resolve(typeof reader.result === 'string' ? reader.result : '');
    };
    reader.onerror = () => {
      reject(new Error('Failed to read SVG file.'));
    };
    reader.readAsText(file);
  });
}

function createBlobObjectUrl(blob: Blob): string {
  if (typeof URL.createObjectURL === 'function') {
    return URL.createObjectURL(blob);
  }
  return `blob:http://localhost/${Math.random().toString(36).slice(2)}`;
}

function revokeBlobObjectUrl(url: string): void {
  if (typeof URL.revokeObjectURL === 'function') {
    URL.revokeObjectURL(url);
  }
}

export function EntityIconPicker({
  entityKind = 'project',
  name,
  identifier,
  value,
  onChange,
  onUploadImage,
  onResetImage,
  maxBytes = DEFAULT_ENTITY_ICON_MAX_BYTES,
  disabled = false,
  className = '',
  testId = 'entity-icon-picker',
}: EntityIconPickerProps): JSX.Element {
  const baseId = useId();
  const [activeTab, setActiveTab] = useState<EntityIconType>(value.iconType);
  const [prevValueType, setPrevValueType] = useState<EntityIconType>(value.iconType);
  if (prevValueType !== value.iconType) {
    setPrevValueType(value.iconType);
    setActiveTab(value.iconType);
  }

  const [emojiSearch, setEmojiSearch] = useState('');
  const [customEmojiInput, setCustomEmojiInput] = useState('');
  const [emojiError, setEmojiError] = useState<string | null>(null);
  const [pictureError, setPictureError] = useState<string | null>(null);
  const [cropFile, setCropFile] = useState<File | null>(null);
  const [isProcessingImage, setIsProcessingImage] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const lastRevokeRef = useRef<(() => void) | null>(null);

  const revokeLastObjectUrl = (): void => {
    if (lastRevokeRef.current) {
      lastRevokeRef.current();
      lastRevokeRef.current = null;
    }
  };

  useEffect(() => {
    return () => {
      revokeLastObjectUrl();
    };
  }, []);

  const filteredEmojis = useMemo(() => {
    const q = emojiSearch.trim().toLowerCase();
    if (!q) {
      return ENTITY_PICKER_EMOJIS;
    }
    return ENTITY_PICKER_EMOJIS.filter(
      (item) =>
        item.label.toLowerCase().includes(q) ||
        item.keywords.some((kw) => kw.includes(q)) ||
        item.emoji === q,
    );
  }, [emojiSearch]);

  const effectiveName = name.trim() || (entityKind === 'project' ? 'Project' : 'Workspace');
  const effectivePreviewUrl = value.previewUrl ?? null;

  const handleSelectLetters = async (): Promise<void> => {
    if (disabled || isProcessingImage) return;
    const wasImage = value.iconType === 'image';
    setEmojiError(null);
    setPictureError(null);
    if (wasImage && onResetImage) {
      setIsProcessingImage(true);
      try {
        await onResetImage();
      } catch (err) {
        setPictureError(err instanceof Error ? err.message : 'Failed to reset icon.');
        return;
      } finally {
        setIsProcessingImage(false);
      }
    }
    setActiveTab('letters');
    revokeLastObjectUrl();
    onChange({
      iconType: 'letters',
      iconEmoji: null,
      imageBlob: null,
      imageFilename: null,
      previewUrl: null,
    });
  };

  const handlePickEmoji = (emoji: string): void => {
    if (disabled || isProcessingImage) return;
    setEmojiError(null);
    setPictureError(null);
    revokeLastObjectUrl();
    setCustomEmojiInput(emoji);
    onChange({
      iconType: 'emoji',
      iconEmoji: emoji,
      imageBlob: null,
      imageFilename: null,
      previewUrl: null,
    });
  };

  const handleCustomEmojiChange = (nextVal: string): void => {
    setCustomEmojiInput(nextVal);
    if (nextVal.length === 0) {
      setEmojiError(null);
      return;
    }
    const check = validateSingleEmojiGrapheme(nextVal);
    if (!check.ok) {
      setEmojiError(check.error ?? 'Invalid emoji.');
    } else {
      setEmojiError(null);
    }
  };

  const handleApplyCustomEmoji = (): void => {
    if (disabled || isProcessingImage) return;
    const check = validateSingleEmojiGrapheme(customEmojiInput);
    if (!check.ok || !check.value) {
      setEmojiError(check.error ?? 'Enter a valid single emoji character.');
      return;
    }
    setEmojiError(null);
    setPictureError(null);
    revokeLastObjectUrl();
    onChange({
      iconType: 'emoji',
      iconEmoji: check.value,
      imageBlob: null,
      imageFilename: null,
      previewUrl: null,
    });
  };

  const emitImageSelection = async (
    blob: Blob | File,
    filename: string,
    previewUrl: string,
    revokeFn: () => void,
  ): Promise<void> => {
    revokeLastObjectUrl();
    lastRevokeRef.current = revokeFn;
    onChange({
      iconType: 'image',
      iconEmoji: null,
      imageBlob: blob,
      imageFilename: filename,
      previewUrl,
    });

    if (onUploadImage) {
      setIsProcessingImage(true);
      try {
        const remoteUrl = await onUploadImage(blob, filename);
        if (typeof remoteUrl === 'string' && remoteUrl.length > 0) {
          revokeLastObjectUrl();
          onChange({
            iconType: 'image',
            iconEmoji: null,
            imageBlob: blob,
            imageFilename: filename,
            previewUrl: remoteUrl,
          });
        }
      } catch (err) {
        setPictureError(err instanceof Error ? err.message : 'Failed to upload icon.');
      } finally {
        setIsProcessingImage(false);
      }
    }
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>): Promise<void> => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file || disabled || isProcessingImage) {
      return;
    }
    setPictureError(null);

    if (file.size <= 0) {
      setPictureError('Selected image file is empty.');
      return;
    }
    if (file.size > maxBytes) {
      const limitMiB = (maxBytes / (1024 * 1024)).toFixed(1).replace(/\.0$/, '');
      setPictureError(`Image exceeds maximum allowed size (${limitMiB} MiB).`);
      return;
    }

    const kind = classifyImageFile(file);
    if (kind === 'unsupported') {
      setPictureError('Unsupported file format. Please upload PNG, JPEG, WebP, or SVG.');
      return;
    }

    if (kind === 'svg') {
      try {
        const rawSvg = await readFileAsText(file);
        const safeSvg = createSafeSvgBlobUrl(rawSvg);
        if (!safeSvg.ok) {
          setPictureError(safeSvg.message);
          return;
        }
        await emitImageSelection(file, file.name || 'icon.svg', safeSvg.blobUrl, safeSvg.revoke);
      } catch (err) {
        setPictureError(err instanceof Error ? err.message : 'Failed to validate SVG file.');
      }
      return;
    }

    setCropFile(file);
  };

  const handleCropSave = async (croppedBlob: Blob): Promise<void> => {
    setCropFile(null);
    const objectUrl = createBlobObjectUrl(croppedBlob);
    await emitImageSelection(croppedBlob, 'icon.png', objectUrl, () => {
      revokeBlobObjectUrl(objectUrl);
    });
  };

  const lettersTabId = `${baseId}-tab-letters`;
  const emojiTabId = `${baseId}-tab-emoji`;
  const pictureTabId = `${baseId}-tab-picture`;
  const lettersPanelId = `${baseId}-panel-letters`;
  const emojiPanelId = `${baseId}-panel-emoji`;
  const picturePanelId = `${baseId}-panel-picture`;
  const searchInputId = `${baseId}-emoji-search`;
  const customEmojiInputId = `${baseId}-emoji-custom`;
  const fileInputId = `${baseId}-file-input`;

  return (
    <div
      className={['entity-icon-picker', className].filter(Boolean).join(' ')}
      data-testid={testId}
    >
      <div className="entity-icon-picker__header">
        <EntityAvatar
          size="xl"
          name={effectiveName}
          identifier={identifier}
          iconType={value.iconType}
          iconEmoji={value.iconEmoji}
          iconUrl={effectivePreviewUrl}
          decorative={false}
          testId={`${testId}-preview`}
        />
        <div className="entity-icon-picker__meta">
          <div className="entity-icon-picker__title">
            {entityKind === 'project' ? 'Project Icon' : 'Workspace Icon'}
          </div>
          <div className="entity-icon-picker__subtitle">
            Choose letters, an emoji, or a custom picture (PNG, JPEG, WebP, or SVG).
          </div>
        </div>
      </div>

      <div
        role="tablist"
        aria-label="Icon mode"
        className="entity-icon-picker__tablist"
        onKeyDown={handleRovingTablistKeyDown}
      >
        <button
          type="button"
          role="tab"
          id={lettersTabId}
          aria-selected={activeTab === 'letters'}
          aria-controls={lettersPanelId}
          tabIndex={activeTab === 'letters' ? 0 : -1}
          disabled={disabled || isProcessingImage}
          className={`entity-icon-picker__tab ${
            activeTab === 'letters' ? 'entity-icon-picker__tab--active' : ''
          }`}
          data-testid={`${testId}-tab-letters`}
          onClick={() => {
            void handleSelectLetters();
          }}
        >
          Letters
        </button>
        <button
          type="button"
          role="tab"
          id={emojiTabId}
          aria-selected={activeTab === 'emoji'}
          aria-controls={emojiPanelId}
          tabIndex={activeTab === 'emoji' ? 0 : -1}
          disabled={disabled || isProcessingImage}
          className={`entity-icon-picker__tab ${
            activeTab === 'emoji' ? 'entity-icon-picker__tab--active' : ''
          }`}
          data-testid={`${testId}-tab-emoji`}
          onClick={() => {
            setActiveTab('emoji');
          }}
        >
          Emoji
        </button>
        <button
          type="button"
          role="tab"
          id={pictureTabId}
          aria-selected={activeTab === 'image'}
          aria-controls={picturePanelId}
          tabIndex={activeTab === 'image' ? 0 : -1}
          disabled={disabled || isProcessingImage}
          className={`entity-icon-picker__tab ${
            activeTab === 'image' ? 'entity-icon-picker__tab--active' : ''
          }`}
          data-testid={`${testId}-tab-picture`}
          onClick={() => {
            setActiveTab('image');
          }}
        >
          Picture
        </button>
      </div>

      {activeTab === 'letters' && (
        <div
          role="tabpanel"
          id={lettersPanelId}
          aria-labelledby={lettersTabId}
          className="entity-icon-picker__panel"
          data-testid={`${testId}-panel-letters`}
        >
          <p className="entity-icon-picker__hint">
            Default letters used unless you pick an emoji or upload a picture
          </p>
        </div>
      )}

      {activeTab === 'emoji' && (
        <div
          role="tabpanel"
          id={emojiPanelId}
          aria-labelledby={emojiTabId}
          className="entity-icon-picker__panel"
          data-testid={`${testId}-panel-emoji`}
        >
          <div className="entity-icon-picker__field">
            <label htmlFor={searchInputId} className="entity-icon-picker__label">
              Filter emojis
            </label>
            <input
              id={searchInputId}
              type="search"
              className="entity-icon-picker__input"
              placeholder="Search by keyword (e.g. rocket, shield, lock)..."
              value={emojiSearch}
              disabled={disabled || isProcessingImage}
              data-testid={`${testId}-emoji-search`}
              onChange={(e) => {
                setEmojiSearch(e.target.value);
              }}
            />
          </div>

          <div
            className="entity-icon-picker__emoji-grid"
            role="group"
            aria-label="Curated icon emojis"
          >
            {filteredEmojis.map((item) => {
              const selected = value.iconType === 'emoji' && value.iconEmoji === item.emoji;
              return (
                <button
                  key={item.id}
                  type="button"
                  disabled={disabled || isProcessingImage}
                  aria-label={`Select ${item.label} emoji ${item.emoji}`}
                  aria-pressed={selected}
                  data-testid={`${testId}-emoji-option-${item.id}`}
                  className={`entity-icon-picker__emoji-btn ${
                    selected ? 'entity-icon-picker__emoji-btn--selected' : ''
                  }`}
                  onClick={() => {
                    handlePickEmoji(item.emoji);
                  }}
                >
                  <span aria-hidden="true">{item.emoji}</span>
                </button>
              );
            })}
            {filteredEmojis.length === 0 && (
              <p className="entity-icon-picker__empty">No matching emojis found.</p>
            )}
          </div>

          <div className="entity-icon-picker__field">
            <label htmlFor={customEmojiInputId} className="entity-icon-picker__label">
              Custom single emoji
            </label>
            <div className="entity-icon-picker__custom-row">
              <input
                id={customEmojiInputId}
                type="text"
                className="entity-icon-picker__input"
                placeholder="Paste 1 emoji (e.g. 🦊)"
                value={customEmojiInput}
                disabled={disabled || isProcessingImage}
                aria-invalid={emojiError ? 'true' : undefined}
                aria-describedby={emojiError ? `${baseId}-emoji-err` : undefined}
                data-testid={`${testId}-emoji-custom-input`}
                onChange={(e) => {
                  handleCustomEmojiChange(e.target.value);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    handleApplyCustomEmoji();
                  }
                }}
              />
              <button
                type="button"
                disabled={disabled || isProcessingImage}
                className="entity-icon-picker__btn entity-icon-picker__btn--secondary"
                data-testid={`${testId}-emoji-custom-apply`}
                onClick={handleApplyCustomEmoji}
              >
                Use Emoji
              </button>
            </div>
            {emojiError && (
              <div
                id={`${baseId}-emoji-err`}
                role="alert"
                className="entity-icon-picker__error"
                data-testid={`${testId}-emoji-error`}
              >
                {emojiError}
              </div>
            )}
          </div>
        </div>
      )}

      {activeTab === 'image' && (
        <div
          role="tabpanel"
          id={picturePanelId}
          aria-labelledby={pictureTabId}
          className="entity-icon-picker__panel"
          data-testid={`${testId}-panel-picture`}
        >
          <p className="entity-icon-picker__hint">
            Upload PNG, JPEG, WebP (cropped to 512x512), or sanitized SVG up to{' '}
            {(maxBytes / (1024 * 1024)).toFixed(1).replace(/\.0$/, '')} MiB.
          </p>

          <div className="entity-icon-picker__picture-actions">
            <label htmlFor={fileInputId} className="entity-icon-picker__sr-only">
              Upload entity icon image
            </label>
            <input
              ref={fileInputRef}
              id={fileInputId}
              type="file"
              accept="image/png,image/jpeg,image/webp,.svg,image/svg+xml"
              disabled={disabled || isProcessingImage}
              className="entity-icon-picker__file-input"
              data-testid={`${testId}-file-input`}
              onChange={(e) => {
                void handleFileChange(e);
              }}
            />
            <button
              type="button"
              disabled={disabled || isProcessingImage}
              className="entity-icon-picker__btn entity-icon-picker__btn--primary"
              data-testid={`${testId}-choose-picture-btn`}
              onClick={() => {
                fileInputRef.current?.click();
              }}
            >
              {value.iconType === 'image' ? 'Replace picture' : 'Upload picture'}
            </button>

            <button
              type="button"
              disabled={disabled || isProcessingImage}
              className="entity-icon-picker__btn entity-icon-picker__btn--secondary"
              data-testid={`${testId}-reset-letters-btn`}
              onClick={() => {
                void handleSelectLetters();
              }}
            >
              Reset to letters
            </button>
          </div>

          {pictureError && (
            <div
              role="alert"
              className="entity-icon-picker__error"
              data-testid={`${testId}-picture-error`}
            >
              {pictureError}
            </div>
          )}
        </div>
      )}

      {cropFile && (
        <AvatarCropModal
          file={cropFile}
          title={entityKind === 'project' ? 'Crop Project Icon' : 'Crop Workspace Icon'}
          isSaving={isProcessingImage}
          onSave={handleCropSave}
          onClose={() => {
            setCropFile(null);
          }}
        />
      )}
    </div>
  );
}
