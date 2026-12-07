/**
 * Security & regression tests for KAN-663 / SEC-WEBUI-001:
 * mediaUrlResolver proxy spoofing, attachment:// traversal, data:image/svg+xml, and airGapMode.
 */

import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { resolveMediaUrl } from '../mediaUrlResolver';
import { SafeMarkdownPreview } from '../../../features/activity/SafeMarkdownPreview';
import { PdfAttachmentCard, isSafePdfDownloadUrl } from '../../../components/attachments/PdfAttachmentCard';
import { MarkdownEditor } from '../../MarkdownEditor';
import { qk } from '../../../api/queryKeys';
import type { SystemStatus } from '../../../app/useSystemStatus';

const VALID_UUID = '0196ed42-1111-7000-8000-000000000663';

function renderWithSystemStatus(ui: React.ReactElement, airGapMode: boolean): ReturnType<typeof render> {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity },
    },
  });
  const status: SystemStatus = {
    deployment_mode: 'standalone',
    persistent_volume: true,
    air_gap_mode: airGapMode,
    local_llm_endpoint_host: null,
  };
  client.setQueryData(qk.systemStatus(), status);
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe('KAN-663 / SEC-WEBUI-001 hardening', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('Case 1: Authorized Happy-Path Non-Regression preserves attachment, raster data, and proxy URLs', () => {
    const attCanonical = resolveMediaUrl(`attachment://att_${VALID_UUID}`);
    expect(attCanonical.kind).toBe('attachment');
    expect(attCanonical.url).toBe(`/api/v1/attachments/${VALID_UUID}`);

    const attLegacy = resolveMediaUrl(`attachment://${VALID_UUID}`);
    expect(attLegacy.kind).toBe('attachment');
    expect(attLegacy.url).toBe(`/api/v1/attachments/${VALID_UUID}`);

    for (const mime of ['png', 'jpeg', 'jpg', 'webp', 'gif']) {
      const uri = `data:image/${mime};base64,AAAA`;
      const res = resolveMediaUrl(uri);
      expect(res.kind).toBe('data');
      expect(res.url).toBe(uri);
    }

    const relProxy = resolveMediaUrl('/api/v1/media-proxy?u=https%3A%2F%2Fcdn.example%2Fa.png');
    expect(relProxy.kind).toBe('proxied-external');
    expect(relProxy.isExternalProxied).toBe(true);

    const md = [
      `[spec.pdf](attachment://att_${VALID_UUID})`,
      '',
      `[legacy.pdf](/api/v1/attachments/${VALID_UUID})`,
      '',
      '![chart](https://cdn.example.com/chart.png)',
    ].join('\n');

    render(<SafeMarkdownPreview markdown={md} />);
    const dlSpec = screen.getByRole('link', { name: 'Download spec.pdf' });
    expect(dlSpec.getAttribute('href')).toBe(`/api/v1/attachments/${VALID_UUID}?download=1`);
    const dlLegacy = screen.getByRole('link', { name: 'Download legacy.pdf' });
    expect(dlLegacy.getAttribute('href')).toBe(`/api/v1/attachments/${VALID_UUID}?download=1`);
  });

  it('Case 2: Closes SEC-WEBUI-001 media-proxy spoofing, attachment:// traversal, svg data URI, /\\ paths, and airGapMode wiring', () => {
    // 1. External URL spoof containing /api/v1/media-proxy is never returned unproxied
    const spoofedProxy = 'https://evil.example/api/v1/media-proxy?/attachments/1234.pdf';
    const resolvedSpoof = resolveMediaUrl(spoofedProxy);
    expect(resolvedSpoof.kind).toBe('proxied-external');
    expect(resolvedSpoof.url).toBe(`/api/v1/media-proxy?u=${encodeURIComponent(spoofedProxy)}`);
    expect(resolvedSpoof.url).not.toBe(spoofedProxy);

    // 2. attachment:// path traversal and non-UUID IDs fail closed
    for (const hostileAtt of [
      'attachment://../../api/v1/admin/keys',
      'attachment://att_../../secret',
      'attachment://not-a-uuid',
      `attachment://${VALID_UUID}?evil=1`,
      'attachment://',
    ]) {
      const res = resolveMediaUrl(hostileAtt);
      expect(res.kind).toBe('invalid');
      expect(res.url).toBe('');
    }

    // 3. data:image/svg+xml blocked fail-closed
    for (const svgUri of [
      'data:image/svg+xml,<svg onload="alert(1)"/>',
      'data:image/svg+xml;base64,PHN2ZyBvbmxvYWQ9ImFsZXJ0KDEpIi8+',
      'DATA:IMAGE/SVG+XML,<svg/>',
    ]) {
      const res = resolveMediaUrl(svgUri);
      expect(res.kind).toBe('invalid');
      expect(res.url).toBe('');
    }

    // 4. Backslash-prefixed /\ relative path rejected
    const backslashPath = resolveMediaUrl('/\\evil.example/payload.png');
    expect(backslashPath.kind).toBe('invalid');
    expect(backslashPath.url).toBe('');

    // 5. SafeMarkdownPreview blocks spoofed PDF attachment card links
    const spoofMd = [
      `[invoice.pdf](${spoofedProxy})`,
      '',
      '[nonapi.pdf](/x/attachments/y/file.pdf)',
      '',
      '[traversal.pdf](attachment://../../api/v1/admin/keys)',
    ].join('\n');
    const { container } = render(<SafeMarkdownPreview markdown={spoofMd} />);
    expect(container.querySelector('.kb-pdf-card')).toBeNull();
    expect(screen.queryByRole('link', { name: 'Download invoice.pdf' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'Download traversal.pdf' })).toBeNull();

    // 6. PdfAttachmentCard blocks external / protocol-relative / backslash downloadUrl & skips meta fetch
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    render(
      <PdfAttachmentCard
        filename="evil.pdf"
        downloadUrl="https://evil.example/api/v1/attachments/0196ed42-1111-7000-8000-000000000001"
      />,
    );
    expect(screen.queryByRole('link', { name: 'Download evil.pdf' })).toBeNull();
    expect(screen.getByTestId('pdf-attachment-card-blocked').textContent).toBe('Blocked URL');
    expect(fetchSpy).not.toHaveBeenCalled();

    expect(isSafePdfDownloadUrl('https://evil.example/a.pdf')).toBe(false);
    expect(isSafePdfDownloadUrl('//evil.example/a.pdf')).toBe(false);
    expect(isSafePdfDownloadUrl('/\\evil.example/a.pdf')).toBe(false);
    expect(isSafePdfDownloadUrl('javascript:alert(1)')).toBe(false);
    expect(isSafePdfDownloadUrl('')).toBe(false);

    // 7. airGapMode wired from useSystemStatus() blocks external images in BOTH SafeMarkdownPreview and MarkdownEditor
    renderWithSystemStatus(
      <div>
        <SafeMarkdownPreview markdown="![tracker](https://evil.example/pixel.png)" />
        <MarkdownEditor
          surface="comment"
          value="![ed](https://evil.example/editor-pixel.png)"
          onChange={vi.fn()}
          ariaLabel="Air-gapped comment editor"
        />
      </div>,
      true,
    );
    const blockedBadges = screen.getAllByText(/External image blocked in Air-Gap Local-Only Mode/i);
    expect(blockedBadges.length).toBeGreaterThanOrEqual(2);
    expect(document.querySelector('img[src*="evil.example"]')).toBeNull();
    expect(document.querySelector('img[src*="media-proxy"]')).toBeNull();
  });

  it('Case 3: Mode parity honors airGapMode override, attachment links, and zero inline JSX style', () => {
    // Explicit airGapMode=false overrides cached air_gap_mode=true for isolated preview harness
    const { container } = renderWithSystemStatus(
      <SafeMarkdownPreview
        airGapMode={false}
        markdown={[
          '![proxied](https://cdn.example.org/img.png)',
          '',
          `[link-doc](attachment://att_${VALID_UUID})`,
          '',
          '[bad-link](attachment://../../bad)',
        ].join('\n')}
        resolveAttachmentUrl={(id) => `/api/v1/attachments/${id}?signed=yes`}
      />,
      true,
    );
    const proxiedImg = container.querySelector('img[src*="/api/v1/media-proxy"]');
    expect(proxiedImg).not.toBeNull();
    const attAnchor = screen.getByRole('link', { name: 'link-doc' });
    expect(attAnchor.getAttribute('href')).toBe(
      `/api/v1/attachments/${VALID_UUID}?signed=yes`,
    );
    expect(screen.queryByRole('link', { name: 'bad-link' })).toBeNull();

    // Zero inline style attributes on SafeMarkdownPreview & PdfAttachmentCard wrapper nodes (only CSSOM transform on MediaViewport img)
    expect(container.querySelector('.safe-md-preview [style]:not(.media-viewport__img)')).toBeNull();
  });

  it('Case 4: Boundary limits handle uppercase attachment UUIDs, URL query merging, and editor unmount', () => {
    const upperUuid = VALID_UUID.toUpperCase();
    const resUpper = resolveMediaUrl(`attachment://att_${upperUuid}`);
    expect(resUpper.kind).toBe('attachment');
    expect(resUpper.url).toBe(`/api/v1/attachments/${encodeURIComponent(upperUuid)}`);

    // Boundary: case-insensitive http URL in airGapMode? Wait: verify lowercase / malformed URL fails safely
    expect(resolveMediaUrl('http://[::1]:bad').kind).toBe('invalid');
    expect(resolveMediaUrl('  \t\n  ').kind).toBe('invalid');

    render(<PdfAttachmentCard filename="empty-id.pdf" downloadUrl="/api/v1/attachments/" testId="pdf-empty-id" />);
    expect(screen.getByTestId('pdf-empty-id-download').getAttribute('href')).toBe(
      '/api/v1/attachments/?download=1',
    );

    const { unmount } = render(
      <MarkdownEditor
        surface="description"
        value="![ok](https://cdn.example.com/ok.png)"
        onChange={vi.fn()}
        ariaLabel="Air-gap boundary editor"
        airGapMode={true}
      />,
    );
    expect(screen.getByText(/External image blocked in Air-Gap Local-Only Mode/i)).toBeDefined();
    act(() => {
      unmount();
    });
  });
});
