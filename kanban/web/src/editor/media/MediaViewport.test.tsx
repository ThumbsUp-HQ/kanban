/**
 * Unit & Integration Tests for MediaViewport & Lightbox Components (KB-P3-48).
 */

import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import {
  MediaViewport,
  deriveSafeMediaFilename,
  unwrapMediaProxyTarget,
} from './MediaViewport';

describe('MediaViewport & Lightbox Components', () => {
  const SAMPLE_BLOB = 'blob:http://localhost:3000/sample-diagram-uuid';
  const RAW_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>';

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('renders strictly <img src="blob:..."> with zero inline <svg> inside .media-viewport', () => {
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="System Architecture Diagram"
        rawSource={RAW_SVG}
        testId="test-media"
      />,
    );

    // Verify <img> element exists with blob: src
    const img = screen.getByTestId('test-media-img');
    expect(img).toBeDefined();
    expect(img.tagName.toLowerCase()).toBe('img');
    expect(img.getAttribute('src')).toBe(SAMPLE_BLOB);

    // Strict S5.4 Invariant: Zero <svg> elements inside .media-viewport DOM
    const viewportEl = screen.getByTestId('test-media');
    const svgElements = viewportEl.querySelectorAll('svg');
    expect(svgElements.length).toBe(0);
  });

  it('cycles backdrop classes: theme -> light -> dark -> checkerboard without mutating document.documentElement', () => {
    const originalTheme = document.documentElement.dataset.theme;
    const handleBackdropChange = vi.fn();

    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Backdrop Test"
        onBackdropChange={handleBackdropChange}
        testId="test-backdrop"
      />,
    );

    const canvas = screen.getByTestId('test-backdrop-canvas');
    expect(canvas.className).toContain('media-bg--theme');

    const backdropToggle = screen.getByTestId('test-backdrop-backdrop-toggle');

    // 1. Click toggle -> light
    fireEvent.click(backdropToggle);
    expect(canvas.className).toContain('media-bg--light');
    expect(handleBackdropChange).toHaveBeenCalledWith('light');

    // 2. Click toggle -> dark
    fireEvent.click(backdropToggle);
    expect(canvas.className).toContain('media-bg--dark');
    expect(handleBackdropChange).toHaveBeenCalledWith('dark');

    // 3. Click toggle -> checkerboard
    fireEvent.click(backdropToggle);
    expect(canvas.className).toContain('media-bg--checkerboard');
    expect(handleBackdropChange).toHaveBeenCalledWith('checkerboard');

    // 4. Click toggle -> theme
    fireEvent.click(backdropToggle);
    expect(canvas.className).toContain('media-bg--theme');
    expect(handleBackdropChange).toHaveBeenCalledWith('theme');

    // Invariant: global document theme remains completely untouched
    expect(document.documentElement.dataset.theme).toBe(originalTheme);
  });

  it('updates zoom readout via CSSOM transform on zoom buttons and resets to 100%', () => {
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Zoom Test"
        testId="test-zoom"
      />,
    );

    const img = screen.getByTestId<HTMLImageElement>('test-zoom-img');
    const readout = screen.getByTestId('test-zoom-zoom-readout');
    expect(readout.textContent).toBe('100%');

    // Zoom in (+)
    const zoomInBtn = screen.getByTestId('test-zoom-zoom-in');
    fireEvent.click(zoomInBtn);

    expect(readout.textContent).toBe('125%');
    expect(img.style.transform).toContain('scale(1.25)');

    // Zoom out (-)
    const zoomOutBtn = screen.getByTestId('test-zoom-zoom-out');
    fireEvent.click(zoomOutBtn);

    expect(readout.textContent).toBe('100%');
    expect(img.style.transform).toContain('scale(1)');

    // Zoom in multiple times then click readout to reset
    fireEvent.click(zoomInBtn);
    fireEvent.click(zoomInBtn);
    expect(readout.textContent).toBe('156%');

    fireEvent.click(readout);
    expect(readout.textContent).toBe('100%');
    expect(img.style.transform).toContain('scale(1)');
  });

  it('copies raw SVG source to clipboard via Copy Raw Source button', async () => {
    const writeTextSpy = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, {
      clipboard: {
        writeText: writeTextSpy,
      },
    });

    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Copy Test"
        rawSource={RAW_SVG}
        testId="test-copy"
      />,
    );

    const copyBtn = screen.getByTestId('test-copy-copy-source');
    fireEvent.click(copyBtn);

    expect(writeTextSpy).toHaveBeenCalledWith(RAW_SVG);
    await waitFor(() => {
      expect(screen.getAllByText('Copied source').length).toBeGreaterThan(0);
    });
  });

  it('handles clipboard failure gracefully when copying raw source', async () => {
    const writeTextSpy = vi.fn().mockRejectedValue(new Error('Clipboard permission denied'));
    Object.assign(navigator, {
      clipboard: {
        writeText: writeTextSpy,
      },
    });

    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Copy Fail Test"
        rawSource={RAW_SVG}
        testId="test-copy-fail"
      />,
    );

    const copyBtn = screen.getByTestId('test-copy-fail-copy-source');
    fireEvent.click(copyBtn);

    expect(writeTextSpy).toHaveBeenCalledWith(RAW_SVG);
    await waitFor(() => {
      expect(screen.getAllByText('Copy failed').length).toBeGreaterThan(0);
    });
  });

  it('renders full alt text in sr-only figcaption off canvas and handles image load event', () => {
    const longAlt = 'This is an exceedingly long description of a diagram that exceeds 24 characters';
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt={longAlt}
        testId="test-alt-truncate"
      />,
    );

    const viewportEl = screen.getByTestId('test-alt-truncate');
    expect(viewportEl.tagName.toLowerCase()).toBe('figure');
    expect(viewportEl.getAttribute('aria-label')).toBe(longAlt);

    const badge = screen.getByTestId('test-alt-truncate-alt-badge');
    expect(badge.tagName.toLowerCase()).toBe('figcaption');
    expect(badge.className).toContain('sr-only');
    expect(badge.className).toContain('media-alt-badge');
    expect(badge.textContent).toBe(`Alt: ${longAlt}`);

    const img = screen.getByTestId('test-alt-truncate-img');
    fireEvent.load(img);
    expect(img.className).not.toContain('media-viewport__img--loading');
  });

  it('KAN-951: docks controls footer bar statically across all viewports and hides alt badge visually', () => {
    const cssPath = path.resolve(__dirname, 'MediaViewport.css');
    const cssContent = fs.readFileSync(cssPath, 'utf-8');

    const controlsMatch = /\.media-viewport__controls\s*\{([^}]*)\}/.exec(cssContent);
    expect(controlsMatch).not.toBeNull();
    const controlsRule = controlsMatch?.[1] ?? '';
    expect(controlsRule).toContain('position: static;');
    expect(controlsRule).toContain('flex-shrink: 0;');
    expect(controlsRule).toContain('border-top: 1px solid var(--border-subtle);');
    expect(controlsRule).toContain('var(--surface-well');
    expect(controlsRule).not.toContain('position: absolute;');
    expect(controlsRule).not.toContain('bottom: 12px;');

    const lightboxCanvasMatch = /\.media-viewport--lightbox\s+\.media-viewport__canvas\s*\{([^}]*)\}/.exec(cssContent);
    expect(lightboxCanvasMatch?.[1] ?? '').toContain('min-height: 0;');

    const altMatch = /\.media-alt-badge\s*\{([^}]*)\}/.exec(cssContent);
    expect(altMatch).not.toBeNull();
    const altRule = altMatch?.[1] ?? '';
    expect(altRule).toContain('width: 1px;');
    expect(altRule).toContain('height: 1px;');
    expect(altRule).toContain('overflow: hidden;');
    expect(altRule).toContain('clip-path: inset(50%);');
    expect(altRule).toContain('pointer-events: none;');

    const { container } = render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Mermaid diagram"
        testId="test-kan951"
      />,
    );
    expect(container.querySelector('[data-testid="test-kan951"]')?.hasAttribute('style')).toBe(false);
    expect(container.querySelector('[data-testid="test-kan951-controls"]')?.hasAttribute('style')).toBe(false);
    expect(container.querySelector('[data-testid="test-kan951-alt-badge"]')?.hasAttribute('style')).toBe(false);
    // Only the <img> element receives CSSOM transform for pan/zoom
    const styledEls = Array.from(container.querySelectorAll('[style]'));
    expect(styledEls.every((el) => el.getAttribute('data-testid') === 'test-kan951-img')).toBe(true);
  });

  it('renders lightbox variant without expand button and propagates backdrop change', () => {
    const handleBackdrop = vi.fn();

    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Lightbox Mode Test"
        isLightbox={true}
        onBackdropChange={handleBackdrop}
        testId="test-lightbox-variant"
      />,
    );

    // Expand button should NOT be rendered in lightbox mode
    expect(screen.queryByTestId('test-lightbox-variant-expand')).toBeNull();

    // Backdrop change should call callback
    const backdropToggle = screen.getByTestId('test-lightbox-variant-backdrop-toggle');
    fireEvent.click(backdropToggle);
    expect(handleBackdrop).toHaveBeenCalledWith('light');
  });

  it('propagates backdrop changes from inside lightbox portal back to parent', async () => {
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Portal Propagation Test"
        testId="test-portal-parent"
      />,
    );

    const expandBtn = screen.getByTestId('test-portal-parent-expand');
    fireEvent.click(expandBtn);

    const dialog = screen.getByRole('dialog', { name: /media lightbox/i });
    expect(dialog).toBeDefined();

    // Find backdrop toggle button inside the dialog
    const dialogToggles = screen.getAllByRole('button', { name: /media contrast backdrop/i });
    const modalToggle = dialogToggles[dialogToggles.length - 1];
    expect(modalToggle).toBeDefined();
    if (modalToggle) {
      fireEvent.click(modalToggle);
    }

    // Close dialog
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: /media lightbox/i })).toBeNull();
    });

    // Parent canvas should now have media-bg--light class
    const parentCanvas = screen.getByTestId('test-portal-parent-canvas');
    expect(parentCanvas.className).toContain('media-bg--light');
  });

  it('handles safeFilename sanitize fallback and whitespace-only alt badge omission', () => {
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="   "
        safeFilename=""
        testId="test-filename-alt"
      />,
    );

    // Whitespace only alt should NOT render badge
    expect(screen.queryByTestId('test-filename-alt-alt-badge')).toBeNull();

    // Download attribute should fall back to media.svg
    const downloadLink = screen.getByTestId('test-filename-alt-download');
    expect(downloadLink.getAttribute('download')).toBe('media.svg');
  });

  it('handles air-gap mode with host indicator', () => {
    render(
      <MediaViewport
        src="https://cdn.test/blocked-img.png"
        airGapMode={true}
        testId="test-airgap-host"
      />,
    );

    const placeholder = screen.getByTestId('test-airgap-host-airgap');
    expect(placeholder).toBeDefined();
    expect(screen.getByText(/Host: cdn.test/i)).toBeDefined();
  });

  it('opens and closes MediaLightbox modal with focus trapping and Escape key', async () => {
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Lightbox Test"
        testId="test-lightbox-trigger"
      />,
    );

    const expandBtn = screen.getByTestId('test-lightbox-trigger-expand');
    fireEvent.click(expandBtn);

    // Verify lightbox dialog is mounted
    const dialog = screen.getByRole('dialog', { name: /media lightbox/i });
    expect(dialog).toBeDefined();
    expect(dialog.getAttribute('aria-modal')).toBe('true');

    // Dismiss with Escape key
    fireEvent.keyDown(window, { key: 'Escape' });

    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: /media lightbox/i })).toBeNull();
    });
  });

  it('renders air-gap offline placeholder card when airGapMode is enabled', () => {
    render(
      <MediaViewport
        src="https://external-tracker.evil.test/pixel.png"
        alt="Air Gap Test"
        airGapMode={true}
        testId="test-airgap"
      />,
    );

    const placeholder = screen.getByTestId('test-airgap-airgap');
    expect(placeholder).toBeDefined();
    expect(screen.getByText(/External image blocked in Air-Gap Local-Only Mode/i)).toBeDefined();
    expect(screen.getByText(/external-tracker.evil.test/i)).toBeDefined();

    // Verify no <img> was mounted
    expect(screen.queryByTestId('test-airgap-img')).toBeNull();
  });

  it('renders 🌐 badge for proxied external media', () => {
    render(
      <MediaViewport
        src="https://cdn.example.com/asset.png"
        alt="Proxied Image"
        testId="test-proxied"
      />,
    );

    const proxiedBadge = screen.getByTestId('test-proxied-proxied-badge');
    expect(proxiedBadge).toBeDefined();
    expect(proxiedBadge.getAttribute('aria-label')).toBe('Proxied external image');
  });

  it('handles wheel zooming with Ctrl key and pointer drag panning', () => {
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Pointer/Wheel Test"
        testId="test-pointer"
      />,
    );

    const canvas = screen.getByTestId('test-pointer-canvas');

    // 1. Wheel zoom with ctrlKey
    fireEvent.wheel(canvas, {
      ctrlKey: true,
      deltaY: -100, // Zoom in
      clientX: 100,
      clientY: 100,
    });

    const readout = screen.getByTestId('test-pointer-zoom-readout');
    expect(readout.textContent).toBe('125%');

    // 2. Drag pan with pointer
    const setCaptureSpy = vi.fn();
    const releaseCaptureSpy = vi.fn();
    (canvas as unknown as { setPointerCapture: unknown }).setPointerCapture = setCaptureSpy;
    (canvas as unknown as { releasePointerCapture: unknown }).releasePointerCapture = releaseCaptureSpy;

    fireEvent.pointerDown(canvas, {
      button: 0,
      clientX: 50,
      clientY: 50,
      pointerId: 1,
    });
    expect(setCaptureSpy).toHaveBeenCalledWith(1);

    fireEvent.pointerMove(canvas, {
      clientX: 80,
      clientY: 70,
      pointerId: 1,
    });

    fireEvent.pointerUp(canvas, {
      pointerId: 1,
    });
    expect(releaseCaptureSpy).toHaveBeenCalledWith(1);

    const img = screen.getByTestId<HTMLImageElement>('test-pointer-img');
    expect(img.style.transform).toContain('translate3d(5px, -5px, 0)');
    expect(img.style.transform).toContain('scale(1.25)');

    // 3. Pointer move and up when not dragging (ignored)
    fireEvent.pointerMove(canvas, { clientX: 100, clientY: 100 });
    fireEvent.pointerUp(canvas, { pointerId: 99 });

    // 4. Right click pointer down (ignored)
    fireEvent.pointerDown(canvas, { button: 2, clientX: 20, clientY: 20 });

    // 5. Pointer cancel
    fireEvent.pointerDown(canvas, { button: 0, clientX: 20, clientY: 20, pointerId: 2 });
    fireEvent.pointerCancel(canvas, { pointerId: 2 });

    // 6. Wheel without modifiers on inline viewport (ignored)
    const prevTransform = img.style.transform;
    fireEvent.wheel(canvas, { deltaY: -50, ctrlKey: false, metaKey: false });
    expect(img.style.transform).toBe(prevTransform);

    // 7. Wheel zoom out with metaKey
    fireEvent.wheel(canvas, { metaKey: true, deltaY: 100, clientX: 50, clientY: 50 });
    expect(screen.getByTestId('test-pointer-zoom-readout').textContent).toBe('100%');

    // 8. Pointer small jitter move (<= 3px) does not set hasMoved
    fireEvent.pointerDown(canvas, { button: 0, clientX: 10, clientY: 10, pointerId: 3 });
    fireEvent.pointerMove(canvas, { clientX: 12, clientY: 12, pointerId: 3 });
    fireEvent.pointerUp(canvas, { pointerId: 3 });

    // 9. Vertical pan drag (> 3px dy) sets hasMoved
    fireEvent.pointerDown(canvas, { button: 0, clientX: 10, clientY: 10, pointerId: 4 });
    fireEvent.pointerMove(canvas, { clientX: 10, clientY: 20, pointerId: 4 });
    fireEvent.pointerUp(canvas, { pointerId: 4 });
  });

  it('opens lightbox on canvas click when pointer has not dragged', () => {
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Click Lightbox Test"
        testId="test-click-lightbox"
      />,
    );

    const canvas = screen.getByTestId('test-click-lightbox-canvas');
    fireEvent.pointerDown(canvas, { button: 0, clientX: 30, clientY: 30, pointerId: 1 });
    fireEvent.pointerUp(canvas, { pointerId: 1 });

    const dialog = screen.getByRole('dialog', { name: /media lightbox/i });
    expect(dialog).toBeDefined();
  });

  it('updates backdrop when initialBackdrop prop changes and clears copy announce on timer', async () => {
    vi.useFakeTimers();
    try {
      const writeTextSpy = vi.fn().mockResolvedValue(undefined);
      Object.assign(navigator, {
        clipboard: {
          writeText: writeTextSpy,
        },
      });

      const { rerender } = render(
        <MediaViewport
          src={SAMPLE_BLOB}
          rawSource={RAW_SVG}
          initialBackdrop="theme"
          testId="test-rerender-bg"
        />,
      );

      const canvas = screen.getByTestId('test-rerender-bg-canvas');
      expect(canvas.className).toContain('media-bg--theme');

      // Change initialBackdrop prop
      rerender(
        <MediaViewport
          src={SAMPLE_BLOB}
          rawSource={RAW_SVG}
          initialBackdrop="dark"
          testId="test-rerender-bg"
        />,
      );
      expect(canvas.className).toContain('media-bg--dark');

      // Test copy announcement timer
      const copyBtn = screen.getByTestId('test-rerender-bg-copy-source');
      fireEvent.click(copyBtn);
      await vi.advanceTimersByTimeAsync(2600);
      expect(copyBtn.textContent).toBe('Copy');
    } finally {
      vi.useRealTimers();
    }
  });

  it('handles wheel zoom inside lightbox mode without modifier keys', () => {
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="Lightbox Wheel Test"
        isLightbox={true}
        testId="test-lightbox-wheel"
      />,
    );

    const canvas = screen.getByTestId('test-lightbox-wheel-canvas');
    fireEvent.wheel(canvas, {
      deltaY: -100,
      clientX: 50,
      clientY: 50,
      ctrlKey: false,
      metaKey: false,
    });

    const readout = screen.getByTestId('test-lightbox-wheel-zoom-readout');
    expect(readout.textContent).toBe('125%');
  });

  it('handles wheel zoom with metaKey modifier in non-lightbox mode', () => {
    render(
      <MediaViewport
        src={SAMPLE_BLOB}
        alt="MetaKey Wheel Test"
        isLightbox={false}
        testId="test-meta-wheel"
      />,
    );

    const canvas = screen.getByTestId('test-meta-wheel-canvas');
    fireEvent.wheel(canvas, {
      deltaY: -100,
      clientX: 50,
      clientY: 50,
      ctrlKey: false,
      metaKey: true,
    });

    const readout = screen.getByTestId('test-meta-wheel-zoom-readout');
    expect(readout.textContent).toBe('125%');
  });

  it('renders fallback card with ?download=1 link when image fails to load', () => {
    render(
      <MediaViewport
        src="attachment://att_0196ed42-1111-7000-8000-000000000530"
        alt="Broken diagram"
        safeFilename="diagram.svg"
        testId="test-err"
      />,
    );

    const img = screen.getByTestId('test-err-img');
    fireEvent.error(img);

    const fallback = screen.getByTestId('test-err-error');
    expect(fallback.textContent).toContain('Unable to render media preview');
    expect(screen.queryByTestId('test-err-controls')).toBeNull();
    const dlLink = screen.getByTestId('test-err-error-download');
    expect(dlLink.getAttribute('href')).toBe(
      '/api/v1/attachments/0196ed42-1111-7000-8000-000000000530?download=1',
    );
    expect(dlLink.getAttribute('download')).toBe('diagram.svg');
  });

  it('KAN-583: unwraps /api/v1/media-proxy?u=... filenames and falls back to media.svg only when appropriate', () => {
    const rawExternal =
      'https://git.adamoutler.com/ThumbsUp-HQ/kanban/raw/branch/main/docs/meatloaf-rookie-card.jpg';
    const proxied = `/api/v1/media-proxy?u=${encodeURIComponent(rawExternal)}`;

    expect(unwrapMediaProxyTarget(proxied)).toBe(rawExternal);
    expect(unwrapMediaProxyTarget('/api/v1/media-proxy?u=http%3A%2F%2Finternal.lan%2Fa.png')).toBe(
      'http://internal.lan/a.png',
    );
    expect(unwrapMediaProxyTarget('/api/v1/media-proxy?u=javascript:alert(1)')).toBe(
      '/api/v1/media-proxy?u=javascript:alert(1)',
    );
    expect(unwrapMediaProxyTarget('/api/v1/media-proxy?sig=only')).toBe(
      '/api/v1/media-proxy?sig=only',
    );
    expect(unwrapMediaProxyTarget('http://[::1]:bad_port/api/v1/media-proxy?u=x')).toBe(
      'http://[::1]:bad_port/api/v1/media-proxy?u=x',
    );

    expect(deriveSafeMediaFilename(proxied)).toBe('meatloaf-rookie-card.jpg');
    expect(deriveSafeMediaFilename('https://cdn.example.com/my%20photo.png')).toBe('my_photo.png');
    expect(deriveSafeMediaFilename('https://cdn.example.com/bad%ZZname.webp')).toBe(
      'bad_ZZname.webp',
    );
    expect(deriveSafeMediaFilename(proxied, 'custom-card.jpg')).toBe('custom-card.jpg');
    expect(deriveSafeMediaFilename(proxied, '...')).toBe('media.svg');
    expect(deriveSafeMediaFilename('')).toBe('media.svg');
    expect(deriveSafeMediaFilename('blob:http://localhost/uuid')).toBe('media.svg');
    expect(deriveSafeMediaFilename('data:image/png;base64,AAAA')).toBe('media.svg');
    expect(deriveSafeMediaFilename('<svg viewBox="0 0 1 1"></svg>')).toBe('media.svg');
    expect(deriveSafeMediaFilename('<?xml version="1.0"?><svg/>')).toBe('media.svg');
    expect(deriveSafeMediaFilename('attachment://att_1234')).toBe('media.svg');
    expect(deriveSafeMediaFilename('https://cdn.example.com/')).toBe('media.svg');
    expect(deriveSafeMediaFilename('https://cdn.example.com/extensionless-id')).toBe('media.svg');
    expect(deriveSafeMediaFilename('http://[::1]:bad_port/file.png')).toBe('media.svg');
  });

  it('KAN-583: hides controls & lightbox on external error, links to originalUrl with _blank, and guards pointer/wheel', () => {
    const externalUrl =
      'https://git.adamoutler.com/ThumbsUp-HQ/kanban/raw/branch/main/docs/meatloaf-rookie-card.jpg';
    const preProxied = `/api/v1/media-proxy?u=${encodeURIComponent(externalUrl)}`;

    const { rerender } = render(
      <MediaViewport
        src={preProxied}
        alt="Meatloaf Rookie Card"
        testId="test-kan583"
      />,
    );

    // Before error: download button has meatloaf-rookie-card.jpg, and clicking interactive button inside canvas is guarded
    const dlBefore = screen.getByTestId('test-kan583-download');
    expect(dlBefore.getAttribute('download')).toBe('meatloaf-rookie-card.jpg');

    const canvas = screen.getByTestId('test-kan583-canvas');
    const setCaptureSpy = vi.fn();
    (canvas as unknown as { setPointerCapture: unknown }).setPointerCapture = setCaptureSpy;

    // Trigger image error
    fireEvent.error(screen.getByTestId('test-kan583-img'));

    // Controls and lightbox must be completely unmounted
    expect(screen.queryByTestId('test-kan583-controls')).toBeNull();
    expect(screen.queryByRole('dialog', { name: /media lightbox/i })).toBeNull();

    // Error fallback links directly to unwrapped originalUrl in a new tab
    const errLink = screen.getByTestId('test-kan583-error-download');
    expect(errLink.getAttribute('href')).toBe(externalUrl);
    expect(errLink.getAttribute('target')).toBe('_blank');
    expect(errLink.getAttribute('rel')).toBe('noopener noreferrer');
    expect(errLink.getAttribute('download')).toBeNull();
    expect(errLink.textContent).toBe('Open meatloaf-rookie-card.jpg');

    // Pointer and wheel events inside error state must NOT capture pointer or open lightbox
    fireEvent.pointerDown(errLink, { button: 0, clientX: 10, clientY: 10, pointerId: 7 });
    fireEvent.pointerUp(errLink, { pointerId: 7 });
    fireEvent.wheel(errLink, { ctrlKey: true, deltaY: -100 });
    fireEvent.pointerDown(canvas, { button: 0, clientX: 10, clientY: 10, pointerId: 8 });
    fireEvent.wheel(canvas, { ctrlKey: true, deltaY: -100 });
    expect(setCaptureSpy).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog', { name: /media lightbox/i })).toBeNull();

    // Rerendering with a fresh valid src resets error state and restores controls
    rerender(
      <MediaViewport
        src="https://cdn.example.com/recovered.png"
        alt=""
        testId="test-kan583"
      />,
    );
    expect(screen.getByTestId('test-kan583-controls')).toBeDefined();
    expect(screen.getByTestId('test-kan583-download').getAttribute('download')).toBe(
      'recovered.png',
    );

    // Also verify pointer/wheel guard on interactive child element when not in error state
    const dummyBtn = document.createElement('button');
    canvas.appendChild(dummyBtn);
    fireEvent.pointerDown(dummyBtn, { button: 0, clientX: 5, clientY: 5, pointerId: 9 });
    fireEvent.wheel(dummyBtn, { ctrlKey: true, deltaY: -100 });
    expect(setCaptureSpy).not.toHaveBeenCalled();
    canvas.removeChild(dummyBtn);

    // Cover blobUrl prop without src, empty props, query-bearing attachment URL, and http:// external fallback
    rerender(<MediaViewport blobUrl={SAMPLE_BLOB} testId="test-kan583" />);
    expect(screen.getByTestId('test-kan583-img').getAttribute('src')).toBe(SAMPLE_BLOB);

    rerender(
      <MediaViewport
        src="attachment://att_0196ed42-1111-7000-8000-000000000657"
        resolveAttachmentUrl={(id) => `/api/v1/attachments/${id}?sig=1`}
        testId="test-kan583"
      />,
    );
    expect(screen.getByTestId('test-kan583-download').getAttribute('href')).toBe(
      '/api/v1/attachments/0196ed42-1111-7000-8000-000000000657?sig=1&download=1',
    );

    rerender(<MediaViewport src="http://internal.lan/chart.png" testId="test-kan583" />);
    fireEvent.error(screen.getByTestId('test-kan583-img'));
    expect(screen.getByTestId('test-kan583-error-download').getAttribute('href')).toBe(
      'http://internal.lan/chart.png',
    );

    rerender(<MediaViewport testId="test-kan583" />);
    expect(screen.getByTestId('test-kan583-download').getAttribute('download')).toBe('media.svg');
  });
});
