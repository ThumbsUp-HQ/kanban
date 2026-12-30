/**
 * Media Viewport Component (KB-P3-48, S5.4, S6.2).
 * Interactive viewport for vector SVGs and raster pictures with 10% - 800%
 * pan/zoom, contrast backdrop cycle, external media shield badge, and lightbox.
 * Strictly compliant with CSP style-src 'self' (zero inline style attributes).
 */

import React, {
  useCallback,
  useEffect,
  useRef,
  useState,
  type JSX,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
} from 'react';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import {
  zoomAtPoint,
  panBy,
  resetTransform,
  formatZoomPercentage,
  buildCssomTransform,
  ZOOM_STEP,
  type TransformState,
  INITIAL_TRANSFORM,
} from './panZoomMath';
import { resolveMediaUrl } from './mediaUrlResolver';
import { MediaLightbox } from './MediaLightbox';
import './MediaViewport.css';

export type MediaBackdropKind = 'theme' | 'light' | 'dark' | 'checkerboard';

const BACKDROP_CYCLE: readonly MediaBackdropKind[] = Object.freeze([
  'theme',
  'light',
  'dark',
  'checkerboard',
]);

/**
 * Unwrap /api/v1/media-proxy?u=<encoded> URLs to recover the target external http(s) URL.
 */
export function unwrapMediaProxyTarget(rawSrc: string): string {
  const trimmed = rawSrc.trim();
  if (trimmed.includes('/api/v1/media-proxy') && trimmed.includes('?')) {
    try {
      const parsed = new URL(trimmed, 'https://kanban.local');
      const target = parsed.searchParams.get('u')?.trim() ?? '';
      if (target.startsWith('https://') || target.startsWith('http://')) {
        return target;
      }
    } catch {
      // Fall back to trimmed input if URL construction fails
    }
  }
  return trimmed;
}

/**
 * Derive a sanitized download/display filename from explicit props or the media URL basename,
 * falling back to 'media.svg' only for blob:, data:, raw <svg, attachment://, or extensionless URLs.
 */
export function deriveSafeMediaFilename(rawSrc: string, explicitFilename?: string): string {
  const explicitTrimmed = explicitFilename?.trim() ?? '';
  if (explicitTrimmed.length > 0) {
    const cleanedExplicit = explicitTrimmed
      .replace(/[^a-zA-Z0-9._-]/g, '_')
      .replace(/^\.+/, '');
    return cleanedExplicit || 'media.svg';
  }

  const trimmed = rawSrc.trim();
  if (
    !trimmed ||
    trimmed.startsWith('blob:') ||
    trimmed.startsWith('data:') ||
    trimmed.startsWith('<svg') ||
    trimmed.startsWith('<?xml') ||
    trimmed.startsWith('attachment://')
  ) {
    return 'media.svg';
  }

  const unwrapped = unwrapMediaProxyTarget(trimmed);
  try {
    const parsed = new URL(unwrapped, 'https://kanban.local');
    const segments = parsed.pathname.split('/').filter(Boolean);
    const rawBasename = segments[segments.length - 1];
    if (!rawBasename) {
      return 'media.svg';
    }
    let decoded = rawBasename;
    try {
      decoded = decodeURIComponent(rawBasename);
    } catch {
      decoded = rawBasename;
    }
    const sanitized = decoded.replace(/[^a-zA-Z0-9._-]/g, '_').replace(/^\.+/, '');
    if (/^.+?\.[a-zA-Z0-9]{1,8}$/.test(sanitized)) {
      return sanitized;
    }
  } catch {
    return 'media.svg';
  }

  return 'media.svg';
}

export interface MediaViewportProps {
  src?: string | undefined;
  blobUrl?: string | undefined;
  kind?: string | undefined;
  alt?: string | undefined;
  rawSource?: string | undefined;
  safeFilename?: string | undefined;
  downloadFilename?: string | undefined;
  isLightbox?: boolean | undefined;
  initialBackdrop?: MediaBackdropKind | undefined;
  onBackdropChange?: ((next: MediaBackdropKind) => void) | undefined;
  airGapMode?: boolean | undefined;
  resolveAttachmentUrl?: ((attachmentId: string) => string) | undefined;
  testId?: string | undefined;
}

export function MediaViewport({
  src,
  blobUrl,
  kind,
  alt = '',
  rawSource,
  safeFilename,
  downloadFilename,
  isLightbox = false,
  initialBackdrop = 'theme',
  onBackdropChange,
  airGapMode = false,
  resolveAttachmentUrl,
  testId = 'media-viewport',
}: MediaViewportProps): JSX.Element {
  const effectiveSrc = blobUrl ?? src ?? '';
  const cleanedFilename = deriveSafeMediaFilename(
    src ?? effectiveSrc,
    downloadFilename ?? safeFilename,
  );
  const [backdrop, setBackdrop] = useState<MediaBackdropKind>(initialBackdrop);
  const [prevInitial, setPrevInitial] = useState(initialBackdrop);
  if (initialBackdrop !== prevInitial) {
    setPrevInitial(initialBackdrop);
    setBackdrop(initialBackdrop);
  }

  const [transform, setTransform] = useState<TransformState>(INITIAL_TRANSFORM);
  const [isLoaded, setIsLoaded] = useState(false);
  const [hasError, setHasError] = useState(false);
  const [prevSrc, setPrevSrc] = useState(effectiveSrc);
  if (effectiveSrc !== prevSrc) {
    setPrevSrc(effectiveSrc);
    setHasError(false);
    setIsLoaded(false);
    setTransform(INITIAL_TRANSFORM);
  }
  const [isLightboxOpen, setIsLightboxOpen] = useState(false);
  const [copyAnnounce, setCopyAnnounce] = useState('');

  const canvasRef = useRef<HTMLDivElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  // Drag pan pointer state
  const isDraggingRef = useRef(false);
  const lastPointerPosRef = useRef({ x: 0, y: 0 });
  const hasMovedRef = useRef(false);

  const resolved = resolveMediaUrl(effectiveSrc, { airGapMode, resolveAttachmentUrl });
  const downloadHref =
    resolved.url.startsWith('/api/v1/attachments/') && !resolved.url.includes('download=')
      ? `${resolved.url}${resolved.url.includes('?') ? '&' : '?'}download=1`
      : resolved.url;
  const unwrappedExternalUrl = unwrapMediaProxyTarget(resolved.originalUrl);
  const isExternalHttpFallback =
    resolved.isExternalProxied &&
    (unwrappedExternalUrl.startsWith('https://') || unwrappedExternalUrl.startsWith('http://'));
  const errorFallbackHref = isExternalHttpFallback ? unwrappedExternalUrl : downloadHref;

  // Apply CSSOM transform strictly to maintain CSP style-src 'self'
  useEffect(() => {
    if (imgRef.current) {
      imgRef.current.style.transform = buildCssomTransform(transform);
    }
  }, [transform]);

  const handleBackdropCycle = useCallback(() => {
    const currentIndex = BACKDROP_CYCLE.indexOf(backdrop);
    const nextIndex = (currentIndex + 1) % BACKDROP_CYCLE.length;
    /* v8 ignore next */
    const nextBackdrop = BACKDROP_CYCLE[nextIndex] ?? 'theme';
    setBackdrop(nextBackdrop);
    onBackdropChange?.(nextBackdrop);
  }, [backdrop, onBackdropChange]);

  const handleZoomIn = useCallback(() => {
    /* v8 ignore next */
    const rect = canvasRef.current?.getBoundingClientRect() ?? { width: 400, height: 300 };
    const focalPoint = { x: rect.width / 2, y: rect.height / 2 };
    setTransform((prev) => zoomAtPoint(prev, focalPoint, ZOOM_STEP));
  }, []);

  const handleZoomOut = useCallback(() => {
    /* v8 ignore next */
    const rect = canvasRef.current?.getBoundingClientRect() ?? { width: 400, height: 300 };
    const focalPoint = { x: rect.width / 2, y: rect.height / 2 };
    setTransform((prev) => zoomAtPoint(prev, focalPoint, 1 / ZOOM_STEP));
  }, []);

  const handleZoomReset = useCallback(() => {
    setTransform(resetTransform());
  }, []);

  const handleWheel = useCallback(
    (e: ReactWheelEvent<HTMLDivElement>) => {
      if (hasError) {
        return;
      }
      const targetEl = e.target as HTMLElement | null;
      if (targetEl?.closest('a, button')) {
        return;
      }
      // Support Ctrl/Cmd+Wheel or general wheel inside lightbox
      if (e.ctrlKey || e.metaKey || isLightbox) {
        e.preventDefault();
        /* v8 ignore next */
        const rect = canvasRef.current?.getBoundingClientRect() ?? { left: 0, top: 0 };
        const focalPoint = { x: e.clientX - rect.left, y: e.clientY - rect.top };
        const factor = e.deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP;
        setTransform((prev) => zoomAtPoint(prev, focalPoint, factor));
      }
    },
    [hasError, isLightbox],
  );

  const handlePointerDown = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      if (hasError || e.button !== 0) {
        return;
      }
      const targetEl = e.target as HTMLElement | null;
      if (targetEl?.closest('a, button')) {
        return;
      }
      isDraggingRef.current = true;
      hasMovedRef.current = false;
      lastPointerPosRef.current = { x: e.clientX, y: e.clientY };
      try {
        if ('setPointerCapture' in e.currentTarget) {
          e.currentTarget.setPointerCapture(e.pointerId);
        }
      } catch {
        // Ignored if pointer capture not supported
      }
    },
    [hasError],
  );

  const handlePointerMove = useCallback((e: ReactPointerEvent<HTMLDivElement>) => {
    if (!isDraggingRef.current) return;
    const dx = e.clientX - lastPointerPosRef.current.x;
    const dy = e.clientY - lastPointerPosRef.current.y;
    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
      hasMovedRef.current = true;
    }
    lastPointerPosRef.current = { x: e.clientX, y: e.clientY };
    setTransform((prev) => panBy(prev, dx, dy));
  }, []);

  const handlePointerUp = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      if (!isDraggingRef.current) return;
      isDraggingRef.current = false;
      try {
        if ('releasePointerCapture' in e.currentTarget) {
          e.currentTarget.releasePointerCapture(e.pointerId);
        }
      } catch {
        // Ignored if pointer capture already lost
      }
      // If pointer didn't drag and image was clicked in inline mode, expand to lightbox
      if (!hasMovedRef.current && !isLightbox) {
        setIsLightboxOpen(true);
      }
    },
    [isLightbox],
  );

  const handleCopyRaw = useCallback(async () => {
    try {
      /* v8 ignore next */
      await navigator.clipboard.writeText(rawSource ?? '');
      setCopyAnnounce('Copied source');
      setTimeout(() => {
        setCopyAnnounce('');
      }, 2500);
    } catch {
      setCopyAnnounce('Copy failed');
    }
  }, [rawSource]);

  // Render air-gap offline placeholder card if blocked
  if (resolved.isAirGapBlocked) {
    return (
      <div className="media-airgap-placeholder" data-testid={`${testId}-airgap`}>
        <div className="media-airgap-placeholder__badge">
          <EmojiHint kind="airGap" />
          <span>External image blocked in Air-Gap Local-Only Mode</span>
        </div>
        <div className="media-airgap-placeholder__host">
          Host: {resolved.originalHost}
        </div>
      </div>
    );
  }

  const containerClasses = [
    'media-viewport',
    isLightbox ? 'media-viewport--lightbox' : '',
    hasError ? 'media-viewport--error' : '',
  ]
    .filter(Boolean)
    .join(' ');

  const canvasClasses = [
    'media-viewport__canvas',
    `media-bg--${backdrop}`,
    hasError ? 'media-viewport__canvas--error' : '',
  ]
    .filter(Boolean)
    .join(' ');

  const imgClasses = [
    'media-viewport__img',
    isLoaded ? 'media-viewport__img--loaded' : 'media-viewport__img--loading',
  ].join(' ');

  return (
    <figure
      className={containerClasses}
      data-testid={testId}
      data-kind={kind}
      aria-label={alt.trim() || undefined}
    >
      {/* Canvas Area */}
      <div
        ref={canvasRef}
        className={canvasClasses}
        data-testid={`${testId}-canvas`}
        onWheel={handleWheel}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
      >
        {!isLoaded && !hasError && (
          <div className="media-viewport__skeleton" data-testid={`${testId}-skeleton`}>
            Loading media...
          </div>
        )}

        {hasError ? (
          <div
            className="media-viewport__error"
            role="status"
            data-testid={`${testId}-error`}
          >
            <span className="media-viewport__error-text">
              Unable to render media preview{alt ? ` (${alt})` : ''}.
            </span>
            <a
              download={isExternalHttpFallback ? undefined : cleanedFilename}
              href={errorFallbackHref}
              target={isExternalHttpFallback ? '_blank' : undefined}
              rel={isExternalHttpFallback ? 'noopener noreferrer' : undefined}
              className="media-btn media-viewport__error-download"
              data-testid={`${testId}-error-download`}
            >
              {isExternalHttpFallback ? `Open ${cleanedFilename}` : `Download ${cleanedFilename}`}
            </a>
          </div>
        ) : (
          <img
            ref={imgRef}
            src={resolved.url}
            alt={alt}
            loading="lazy"
            decoding="async"
            className={imgClasses}
            data-testid={`${testId}-img`}
            onLoad={() => {
              setIsLoaded(true);
              setHasError(false);
            }}
            onError={() => {
              setIsLoaded(true);
              setHasError(true);
              setIsLightboxOpen(false);
            }}
          />
        )}
      </div>

      {/* Screen-reader-only alt caption (moved off visual diagram canvas) */}
      {alt && alt.trim().length > 0 && (
        <figcaption
          className="sr-only media-alt-badge"
          data-testid={`${testId}-alt-badge`}
        >
          Alt: {alt}
        </figcaption>
      )}

      {/* Docked Footer Controls Bar (hidden when media fails to load) */}
      {!hasError && (
        <div className="media-viewport__controls" data-testid={`${testId}-controls`}>
          {/* Contrast Backdrop Toggle */}
          <EmojiHint
            kind="mediaBackdrop"
            variant="interactive"
            onActivate={handleBackdropCycle}
            testId={`${testId}-backdrop-toggle`}
          />

          {/* Zoom Out Button */}
          <button
            type="button"
            className="media-btn"
            aria-label="Zoom out"
            onClick={handleZoomOut}
            data-testid={`${testId}-zoom-out`}
          >
            -
          </button>

          {/* Zoom Level Indicator / Reset Button */}
          <button
            type="button"
            className="media-btn media-btn--zoom-readout"
            aria-label="Reset zoom to 100%"
            onClick={handleZoomReset}
            data-testid={`${testId}-zoom-readout`}
          >
            {formatZoomPercentage(transform.scale)}
          </button>

          {/* Zoom In Button */}
          <button
            type="button"
            className="media-btn"
            aria-label="Zoom in"
            onClick={handleZoomIn}
            data-testid={`${testId}-zoom-in`}
          >
            +
          </button>

          {/* Proxied External Media Badge */}
          {resolved.isExternalProxied && (
            <EmojiHint
              kind="externalMedia"
              testId={`${testId}-proxied-badge`}
            />
          )}

          {/* Copy Raw Source Button (if SVG / text source available) */}
          {rawSource && (
            <button
              type="button"
              className="media-btn"
              aria-label="Copy raw source"
              onClick={() => {
                void handleCopyRaw();
              }}
              data-testid={`${testId}-copy-source`}
            >
              {copyAnnounce || 'Copy'}
            </button>
          )}

          {/* Download Media Asset Button */}
          <a
            download={cleanedFilename}
            href={downloadHref}
            className="media-btn"
            aria-label="Download media asset"
            data-testid={`${testId}-download`}
          >
            ⬇
          </a>

          {/* Expand in Lightbox Button */}
          {!isLightbox && (
            <button
              ref={triggerRef}
              type="button"
              className="media-btn media-btn--icon"
              aria-label="Expand in lightbox"
              onClick={() => {
                setIsLightboxOpen(true);
              }}
              data-testid={`${testId}-expand`}
            >
              ⤢
            </button>
          )}
        </div>
      )}

      {/* Screen Reader Announcement for Copy */}
      <span className="sr-only" aria-live="polite">
        {copyAnnounce}
      </span>

      {/* Lightbox Dialog Portal */}
      {!isLightbox && !hasError && (
        <MediaLightbox
          isOpen={isLightboxOpen}
          onClose={() => {
            setIsLightboxOpen(false);
          }}
          src={resolved.url}
          alt={alt}
          rawSource={rawSource}
          backdrop={backdrop}
          onBackdropChange={(next) => {
            setBackdrop(next);
          }}
          safeFilename={cleanedFilename}
          triggerRef={triggerRef}
        />
      )}
    </figure>
  );
}
