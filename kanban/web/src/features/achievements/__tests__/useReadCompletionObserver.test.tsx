// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act, cleanup } from '@testing-library/react';
import React from 'react';
import { EditorState } from 'prosemirror-state';
import { EditorView } from 'prosemirror-view';
import { editorSchema } from '../../../editor/schema';
import {
  createSparkleCompletionPlugin,
  sparklePluginKey,
  acceptSparkleSuggestion,
} from '../../../editor/sparkle/SparkleCompletionPlugin';
import { INITIAL_SPARKLE_STATE } from '../../../editor/sparkle/sparkleMachine';
import { registerShortcut } from '../../../app/shortcuts';
import { ThemeProvider, useTheme } from '../../../theme/ThemeProvider';
import { setCsrfToken } from '../../../api/client';
import * as apiClient from '../../../api/client';
import {
  enqueueTelemetryEvent,
  flushTelemetryQueue,
  getTelemetryQueueLengthForTesting,
  resetTelemetryClientForTesting,
  TELEMETRY_ENDPOINT,
  TELEMETRY_FLUSH_INTERVAL_MS,
  TELEMETRY_MAX_BATCH_SIZE,
} from '../telemetryClient';
import {
  computeReadDwellMs,
  countWords,
  useReadCompletionObserver,
} from '../useReadCompletionObserver';
import type { TelemetryObjectKind } from '../telemetryTypes';

interface ObserverTestHarnessProps {
  objectId: string | null | undefined;
  objectKind: TelemetryObjectKind;
  contentRevision?: string | null | undefined;
  wordCount: number;
  enabled?: boolean | undefined;
  mountSentinel?: boolean | undefined;
}

function ObserverTestHarness({
  objectId,
  objectKind,
  contentRevision,
  wordCount,
  enabled = true,
  mountSentinel = true,
}: ObserverTestHarnessProps): React.JSX.Element {
  const sentinelRef = useReadCompletionObserver({
    objectId,
    objectKind,
    contentRevision,
    wordCount,
    enabled,
  });

  return (
    <div>
      {mountSentinel && <div ref={sentinelRef} data-testid="read-sentinel" />}
    </div>
  );
}

describe('useReadCompletionObserver and telemetryClient', () => {
  const originalIntersectionObserver = globalThis.IntersectionObserver;
  const originalFetch = globalThis.fetch;
  let observerCallbacks: ((entries: IntersectionObserverEntry[]) => void)[] = [];
  let disconnectSpy: ReturnType<typeof vi.fn>;
  let observeSpy: ReturnType<typeof vi.fn>;
  let visibilityStateValue: DocumentVisibilityState = 'visible';

  beforeEach(() => {
    vi.useFakeTimers();
    resetTelemetryClientForTesting();
    setCsrfToken(null);
    observerCallbacks = [];
    disconnectSpy = vi.fn();
    observeSpy = vi.fn();
    visibilityStateValue = 'visible';

    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => visibilityStateValue,
    });

    class MockIntersectionObserver {
      constructor(cb: (entries: IntersectionObserverEntry[]) => void) {
        observerCallbacks.push(cb);
      }
      observe = observeSpy;
      disconnect = disconnectSpy;
      unobserve = vi.fn();
      takeRecords = () => [];
      root = null;
      rootMargin = '';
      thresholds = [];
    }

    globalThis.IntersectionObserver =
      MockIntersectionObserver as unknown as typeof IntersectionObserver;
  });

  afterEach(() => {
    cleanup();
    resetTelemetryClientForTesting();
    setCsrfToken(null);
    globalThis.IntersectionObserver = originalIntersectionObserver;
    globalThis.fetch = originalFetch;
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  function triggerIntersection(isIntersecting: boolean, index = observerCallbacks.length - 1): void {
    const cb = observerCallbacks[index];
    if (!cb) {
      throw new Error('IntersectionObserver callback not registered');
    }
    cb([{ isIntersecting } as IntersectionObserverEntry]);
  }

  function setVisibility(nextState: DocumentVisibilityState): void {
    visibilityStateValue = nextState;
    document.dispatchEvent(new Event('visibilitychange'));
  }

  it('computes dwell bounds and word counts accurately', () => {
    expect(computeReadDwellMs(0)).toBe(2000);
    expect(computeReadDwellMs(-10)).toBe(2000);
    expect(computeReadDwellMs(Number.NaN)).toBe(2000);
    expect(computeReadDwellMs(10)).toBe(2000);
    expect(computeReadDwellMs(50)).toBe(6000);
    expect(computeReadDwellMs(500)).toBe(15000);

    expect(countWords(null)).toBe(0);
    expect(countWords(undefined)).toBe(0);
    expect(countWords('   \n\t  ')).toBe(0);
    expect(countWords('one two   three\nfour')).toBe(4);
  });

  it('safely no-ops when IntersectionObserver is unavailable or disabled', () => {
    const mockIO = globalThis.IntersectionObserver;
    // @ts-expect-error simulating missing IntersectionObserver in jsdom
    globalThis.IntersectionObserver = undefined;

    render(
      <ObserverTestHarness
        objectId="obj-no-io"
        objectKind="issue"
        wordCount={10}
      />,
    );
    expect(getTelemetryQueueLengthForTesting()).toBe(0);

    globalThis.IntersectionObserver = mockIO;

    render(
      <ObserverTestHarness
        objectId="obj-disabled"
        objectKind="doc"
        wordCount={10}
        enabled={false}
      />,
    );
    expect(observeSpy).not.toHaveBeenCalled();

    render(
      <ObserverTestHarness
        objectId={null}
        objectKind="doc"
        wordCount={10}
      />,
    );
    expect(observeSpy).not.toHaveBeenCalled();
  });

  it('requires intersection and full visible dwell before queueing full_read', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    globalThis.fetch = fetchMock;
    setCsrfToken('csrf-abc');

    render(
      <ObserverTestHarness
        objectId="issue-uuid-1"
        objectKind="issue"
        contentRevision="rev-1"
        wordCount={30}
      />,
    );

    expect(observeSpy).toHaveBeenCalledTimes(1);

    // 30 * 120 = 3600ms dwell
    act(() => {
      triggerIntersection(true);
    });
    act(() => {
      vi.advanceTimersByTime(3599);
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(0);

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(1);
    expect(disconnectSpy).toHaveBeenCalledTimes(1);

    // Flush after 3000ms batch timer
    await act(async () => {
      vi.advanceTimersByTime(TELEMETRY_FLUSH_INTERVAL_MS);
      await Promise.resolve();
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(TELEMETRY_ENDPOINT);
    expect(init.method).toBe('POST');
    expect((init.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-abc');
    const parsed = JSON.parse(init.body as string) as {
      events: {
        event_kind: string;
        object_id: string;
        object_kind: string;
        content_revision: string;
        dwell_ms: number;
      }[];
    };
    expect(parsed.events).toHaveLength(1);
    expect(parsed.events[0]).toEqual({
      event_kind: 'full_read',
      object_id: 'issue-uuid-1',
      object_kind: 'issue',
      content_revision: 'rev-1',
      dwell_ms: 3600,
    });
  });

  it('pauses dwell on hidden tab and viewport exit, resuming for remaining time', () => {
    render(
      <ObserverTestHarness
        objectId="doc-uuid-2"
        objectKind="doc"
        wordCount={40}
      />,
    );
    // 40 * 120 = 4800ms
    act(() => {
      triggerIntersection(true);
      vi.advanceTimersByTime(2000);
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(0);

    // Tab becomes hidden for 10s
    act(() => {
      setVisibility('hidden');
      vi.advanceTimersByTime(10000);
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(0);

    // Tab becomes visible again; 2800ms remaining -> leave viewport after 1000ms
    act(() => {
      setVisibility('visible');
      vi.advanceTimersByTime(1000);
      triggerIntersection(false);
      vi.advanceTimersByTime(5000);
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(0);

    // Re-enter viewport; 1800ms remaining
    act(() => {
      triggerIntersection(true);
      vi.advanceTimersByTime(1799);
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(0);

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(1);
  });

  it('deduplicates full_read beacons per object_id + content_revision in session', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    globalThis.fetch = fetchMock;

    enqueueTelemetryEvent({
      event_kind: 'full_read',
      object_id: 'wiki-home',
      object_kind: 'wiki',
      content_revision: 'r1',
      dwell_ms: 2000,
    });
    enqueueTelemetryEvent({
      event_kind: 'full_read',
      object_id: 'wiki-home',
      object_kind: 'wiki',
      content_revision: 'r1',
      dwell_ms: 2500,
    });
    enqueueTelemetryEvent({
      event_kind: 'full_read',
      object_id: 'wiki-home',
      object_kind: 'wiki',
      content_revision: 'r2',
      dwell_ms: 2200,
    });

    expect(getTelemetryQueueLengthForTesting()).toBe(2);

    await act(async () => {
      await flushTelemetryQueue();
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(
      (fetchMock.mock.calls[0] as [string, RequestInit])[1].body as string,
    ) as { events: unknown[] };
    expect(body.events).toHaveLength(2);
  });

  it('flushes immediately at 20 events, on visibilitychange hidden, and silently catches network failures', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error('Network down'));
    globalThis.fetch = fetchMock;

    for (let i = 0; i < TELEMETRY_MAX_BATCH_SIZE; i += 1) {
      enqueueTelemetryEvent({
        event_kind: 'shortcut_used',
        shortcut_key: `key-${String(i)}`,
      });
    }

    await act(async () => {
      await Promise.resolve();
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(getTelemetryQueueLengthForTesting()).toBe(0);

    // Enqueue 1 more and flush via visibilitychange -> hidden
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 500 }));
    enqueueTelemetryEvent({ event_kind: 'theme_dark' });
    expect(getTelemetryQueueLengthForTesting()).toBe(1);

    await act(async () => {
      setVisibility('hidden');
      await Promise.resolve();
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(getTelemetryQueueLengthForTesting()).toBe(0);

    // Calling flush when empty is a no-op, and visibilitychange while visible or empty does not flush
    setVisibility('visible');
    setVisibility('hidden');
    await act(async () => {
      await flushTelemetryQueue();
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('wires UX hooks in SparkleCompletionPlugin, shortcuts, and ThemeProvider', () => {
    // 1. shortcuts
    const shortcutHandler = vi.fn();
    const unregister = registerShortcut('Mod+K', shortcutHandler);
    const isMac = /Mac|iPhone|iPad|iPod/i.test(navigator.userAgent);
    window.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'k',
        metaKey: isMac,
        ctrlKey: !isMac,
      }),
    );
    expect(shortcutHandler).toHaveBeenCalledTimes(1);
    expect(getTelemetryQueueLengthForTesting()).toBe(1);
    unregister();

    // 2. ThemeProvider
    function ThemeTrigger(): React.JSX.Element {
      const { setTheme } = useTheme();
      return (
        <button
          type="button"
          data-testid="dark-btn"
          onClick={() => {
            setTheme('dark');
          }}
        >
          Dark
        </button>
      );
    }
    localStorage.clear();
    render(
      <ThemeProvider>
        <ThemeTrigger />
      </ThemeProvider>,
    );
    act(() => {
      screen.getByTestId('dark-btn').click();
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(2);

    // 3. SparkleCompletionPlugin
    const container = document.createElement('div');
    document.body.appendChild(container);
    const doc = editorSchema.nodes.doc.create(null, [
      editorSchema.nodes.paragraph.create(null, [editorSchema.text('Hello')]),
    ]);
    const plugin = createSparkleCompletionPlugin({ renderOverlay: false });
    const state = EditorState.create({ doc, schema: editorSchema, plugins: [plugin] });
    const view = new EditorView(container, { state });
    const tr = view.state.tr.setMeta(sparklePluginKey, {
      type: 'SET_MACHINE_STATE',
      machine: {
        ...INITIAL_SPARKLE_STATE,
        name: 'READY_BLINKING',
        context: {
          ...INITIAL_SPARKLE_STATE.context,
          suggestion: ' world',
        },
      },
      activeSuggestion: ' world',
      activePos: view.state.selection.from,
      completionId: 'comp-uuid-123',
    });
    view.dispatch(tr);
    expect(acceptSparkleSuggestion(view)).toBe(true);
    expect(getTelemetryQueueLengthForTesting()).toBe(3);

    // Also verify acceptSparkleSuggestion without completionId
    const tr2 = view.state.tr.setMeta(sparklePluginKey, {
      type: 'SET_MACHINE_STATE',
      machine: {
        ...INITIAL_SPARKLE_STATE,
        name: 'READY_BLINKING',
        context: {
          ...INITIAL_SPARKLE_STATE.context,
          suggestion: '!',
        },
      },
      activeSuggestion: '!',
      activePos: view.state.selection.from,
      completionId: null,
    });
    view.dispatch(tr2);
    expect(acceptSparkleSuggestion(view)).toBe(true);
    expect(getTelemetryQueueLengthForTesting()).toBe(4);

    view.destroy();
    container.remove();
  });

  it('covers observer unmount/completed guards, cookie CSRF fallback, concurrent flush, and missing fetch', async () => {
    // 1. Trigger observer callback after unmount and system-time immediate completion
    const { unmount } = render(
      <ObserverTestHarness
        objectId="issue-edge-1"
        objectKind="issue"
        wordCount={10}
      />,
    );
    act(() => {
      triggerIntersection(true);
      vi.advanceTimersByTime(1000);
      triggerIntersection(false);
      // Jump wall clock past remainingMs, then re-enter -> remainingMs === 0 immediate completeRead
      vi.setSystemTime(Date.now() + 5000);
    });
    // Actually accumulated was 1000ms; simulate partial dwell with Date.now jump while active:
    unmount();
    // Callback invoked after unmount is safely ignored
    act(() => {
      triggerIntersection(true, observerCallbacks.length - 1);
    });

    // Immediate remainingMs === 0 when accumulated >= requiredDwellMs, plus redundant visible event
    render(
      <ObserverTestHarness
        objectId="issue-edge-2"
        objectKind="issue"
        wordCount={10}
      />,
    );
    act(() => {
      triggerIntersection(true);
      // Redundant visibilitychange while already visible & intersecting
      document.dispatchEvent(new Event('visibilitychange'));
      vi.setSystemTime(Date.now() + 2500);
      setVisibility('hidden');
      setVisibility('visible');
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(1);

    // 2. Cookie CSRF fallback + concurrent flushTelemetryQueue + missing fetch
    document.cookie = 'kb_csrf=cookie-fallback-token; Path=/';
    let resolveDeferred!: (res: Response) => void;
    const deferredFetch = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveDeferred = resolve;
          }),
      )
      .mockResolvedValue(new Response(null, { status: 202 }));
    globalThis.fetch = deferredFetch;

    const p1 = flushTelemetryQueue();
    // Enqueue another event while p1 is in-flight, then trigger concurrent flush
    enqueueTelemetryEvent({ event_kind: 'theme_dark' });
    const p2 = flushTelemetryQueue();

    resolveDeferred(new Response(null, { status: 202 }));
    await act(async () => {
      await Promise.all([p1, p2]);
    });
    expect(deferredFetch).toHaveBeenCalledTimes(2);
    const firstHeaders = (deferredFetch.mock.calls[0] as [string, RequestInit])[1]
      .headers as Record<string, string>;
    expect(firstHeaders['X-CSRF-Token']).toBe('cookie-fallback-token');

    // Cookie CSRF fallback when getCsrfToken throws + malformed cookie decode fallback
    vi.spyOn(apiClient, 'getCsrfToken').mockImplementation(() => {
      throw new Error('partial mock');
    });
    document.cookie = 'kb_csrf=%E0%A4%A; Path=/';
    globalThis.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    enqueueTelemetryEvent({ event_kind: 'theme_dark' });
    await act(async () => {
      await flushTelemetryQueue();
    });
    expect(
      ((globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls[0] as [string, RequestInit])[1]
        .headers as Record<string, string>,
    ).toHaveProperty('X-CSRF-Token', '%E0%A4%A');

    document.cookie = 'kb_csrf=valid-cookie-2; Path=/';
    enqueueTelemetryEvent({ event_kind: 'theme_dark' });
    await act(async () => {
      await flushTelemetryQueue();
    });
    expect(
      ((globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls[1] as [string, RequestInit])[1]
        .headers as Record<string, string>,
    ).toHaveProperty('X-CSRF-Token', 'valid-cookie-2');

    // Missing fetch guard
    // @ts-expect-error testing missing fetch
    globalThis.fetch = undefined;
    enqueueTelemetryEvent({ event_kind: 'shortcut_used', shortcut_key: 'C' });
    await act(async () => {
      await flushTelemetryQueue();
    });
    expect(getTelemetryQueueLengthForTesting()).toBe(0);
    document.cookie = 'kb_csrf=; Path=/; Max-Age=0';
  });
});
