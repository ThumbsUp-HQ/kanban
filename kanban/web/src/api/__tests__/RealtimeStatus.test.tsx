// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { RealtimeClient, WS_FAILURES_BEFORE_SSE } from '../realtime.ts';
import { RealtimeStatus } from '../RealtimeStatus.tsx';
import { RealtimeProvider } from '../../realtime/context';

class FakeWebSocket {
  static readonly OPEN = 1;
  static instances: FakeWebSocket[] = [];
  readyState = 0;
  closed = false;
  onopen: (() => void) | null = null;
  onclose: ((ev?: CloseEvent) => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
  }
  send(): void {
    // no-op
  }
  close(): void {
    this.closed = true;
    this.readyState = 3;
  }
  open(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }
  closeWithCode(code: number): void {
    this.readyState = 3;
    this.onclose?.(new CloseEvent('close', { code }));
  }
}

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  closed = false;
  onerror: ((ev: Event) => void) | null = null;
  constructor(readonly url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(): void {
    // no-op
  }
  close(): void {
    this.closed = true;
  }
}

describe('KAN-865 RealtimeStatus banner honesty and live lifecycle transitions', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    vi.useFakeTimers();
    window.sessionStorage.clear();
    FakeWebSocket.instances = [];
    FakeEventSource.instances = [];
    vi.stubGlobal('WebSocket', FakeWebSocket);
    vi.stubGlobal('EventSource', FakeEventSource);
    Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: true });
    vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  });

  afterEach(() => {
    queryClient.clear();
    window.sessionStorage.clear();
    Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: true });
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('shows Reconnecting... instead of Offline whenever reconnectScheduled is true, and hides seconds from screen-reader live region', () => {
    const { rerender } = render(
      <RealtimeStatus state="closed" reconnectScheduled={true} />,
    );
    const chip = document.querySelector('.realtime-status-chip');
    expect(chip?.getAttribute('data-state')).toBe('reconnecting');
    expect(chip?.textContent).toBe('Reconnecting...');

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(chip?.textContent).toBe('Reconnecting... 2s');
    const hiddenTick = chip?.querySelector('[aria-hidden="true"]');
    expect(hiddenTick?.textContent).toBe(' 2s');

    // Only shows Offline when closed AND no reconnect scheduled
    rerender(<RealtimeStatus state="closed" reconnectScheduled={false} />);
    expect(document.querySelector('.realtime-status-chip')?.textContent).toBe(
      'Offline - changes will sync when reconnected',
    );
  });

  it('surfaces 4403 origin mismatch diagnostic in SSE fallback chip while preserving KAN-600 dismissibility', () => {
    const client = new RealtimeClient({
      random: () => 0.5,
      session: { authenticated: true, mfa_pending: false },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider
          client={client}
          autoConnect={true}
          bindInvalidation={false}
          session={{ authenticated: true, mfa_pending: false }}
        >
          <RealtimeStatus />
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    // 4403 x3 -> reconnecting -> sse-fallback with diagnostic, NEVER latched Offline
    for (let i = 0; i < WS_FAILURES_BEFORE_SSE; i += 1) {
      act(() => {
        FakeWebSocket.instances.at(-1)?.closeWithCode(4403);
      });
      if (i < WS_FAILURES_BEFORE_SSE - 1) {
        expect(document.querySelector('.realtime-status-chip')?.getAttribute('data-state')).toBe(
          'reconnecting',
        );
        act(() => {
          vi.runOnlyPendingTimers();
        });
      }
    }

    const sseChip = document.querySelector('.realtime-status-chip');
    expect(sseChip?.getAttribute('data-state')).toBe('sse-fallback');
    expect(sseChip?.textContent).toContain('Live updates via fallback channel');
    expect(screen.getByTestId('realtime-status-diagnostic').textContent).toContain('4403');

    // KAN-600 dismissible chip still works cleanly
    fireEvent.click(screen.getByTestId('dismiss-sse-fallback-btn'));
    expect(document.querySelector('.realtime-status-chip')).toBeNull();
    expect(window.sessionStorage.getItem('kb_dismiss_sse_fallback_notice')).toBe('1');
  });

  it('transitions open -> offline banner -> reconnecting -> open automatically on online toggle without page reload', () => {
    const client = new RealtimeClient({
      random: () => 0.5,
      session: { authenticated: true, mfa_pending: false },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider
          client={client}
          autoConnect={true}
          bindInvalidation={false}
          session={{ authenticated: true, mfa_pending: false }}
        >
          <RealtimeStatus />
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    act(() => {
      FakeWebSocket.instances.at(-1)?.open();
    });
    expect(document.querySelector('.realtime-status-chip')).toBeNull();

    // Go offline -> Offline banner appears
    act(() => {
      Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: false });
      window.dispatchEvent(new Event('offline'));
    });
    expect(document.querySelector('.realtime-status-chip')?.textContent).toBe(
      'Offline - changes will sync when reconnected',
    );

    // Go online -> Reconnecting... -> WS opens -> banner disappears without reload
    act(() => {
      Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: true });
      window.dispatchEvent(new Event('online'));
    });
    expect(document.querySelector('.realtime-status-chip')?.getAttribute('data-state')).toBe(
      'reconnecting',
    );

    act(() => {
      vi.runOnlyPendingTimers();
    });
    act(() => {
      FakeWebSocket.instances.at(-1)?.open();
    });
    expect(document.querySelector('.realtime-status-chip')).toBeNull();
  });
});
