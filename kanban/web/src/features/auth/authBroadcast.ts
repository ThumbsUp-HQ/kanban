// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Cross-tab authentication synchronization channel (KAN-853).
 * Broadcasts minimal `{ type: 'AUTH_STATE_CHANGED', ts }` signals via
 * BroadcastChannel('kb_auth') and localStorage('kb_auth_sync') with zero URLs or tokens.
 * Receivers must re-verify session state with GET /api/v1/auth/session.
 */

export const AUTH_BROADCAST_CHANNEL = 'kb_auth';
export const AUTH_SYNC_STORAGE_KEY = 'kb_auth_sync';

export interface AuthStateChangedMessage {
  readonly type: 'AUTH_STATE_CHANGED';
  readonly ts: number;
}

function isAuthStateChangedMessage(value: unknown): value is AuthStateChangedMessage {
  if (!value || typeof value !== 'object') {
    return false;
  }
  const record = value as Record<string, unknown>;
  return record.type === 'AUTH_STATE_CHANGED' && typeof record.ts === 'number';
}

export function emitAuthStateChanged(): void {
  const payload: AuthStateChangedMessage = {
    type: 'AUTH_STATE_CHANGED',
    ts: Date.now(),
  };

  if (typeof BroadcastChannel !== 'undefined') {
    let channel: BroadcastChannel | null = null;
    try {
      channel = new BroadcastChannel(AUTH_BROADCAST_CHANNEL);
      channel.postMessage(payload);
    } catch {
      // Ignore environments restricting BroadcastChannel
    } finally {
      try {
        channel?.close();
      } catch {
        // Ignore close errors
      }
    }
  }

  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(AUTH_SYNC_STORAGE_KEY, JSON.stringify(payload));
    } catch {
      // Ignore storage quota / privacy mode errors
    }
  }
}

export function subscribeAuthStateChanged(onChanged: () => void): () => void {
  let channel: BroadcastChannel | null = null;

  if (typeof BroadcastChannel !== 'undefined') {
    try {
      channel = new BroadcastChannel(AUTH_BROADCAST_CHANNEL);
      channel.addEventListener('message', (event: MessageEvent<unknown>) => {
        if (isAuthStateChangedMessage(event.data)) {
          onChanged();
        }
      });
    } catch {
      channel = null;
    }
  }

  const handleStorage = (event: StorageEvent): void => {
    if (event.key !== AUTH_SYNC_STORAGE_KEY || !event.newValue) {
      return;
    }
    try {
      const parsed: unknown = JSON.parse(event.newValue);
      if (isAuthStateChangedMessage(parsed)) {
        onChanged();
      }
    } catch {
      // Ignore malformed payloads
    }
  };

  if (typeof window !== 'undefined') {
    window.addEventListener('storage', handleStorage);
  }

  return () => {
    if (channel) {
      try {
        channel.close();
      } catch {
        // Ignore close errors
      }
    }
    if (typeof window !== 'undefined') {
      window.removeEventListener('storage', handleStorage);
    }
  };
}
