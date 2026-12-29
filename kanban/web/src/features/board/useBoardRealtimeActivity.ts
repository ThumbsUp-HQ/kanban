// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { useCallback, useEffect, useRef, useState } from 'react';
import type { IssueUpdatedEventDetail, RealtimeClient, RealtimeEvent } from '../../api/realtime.ts';
import type { BoardIssue, BoardWorkflowState } from './boardApi.ts';

export const SWEEP_DURATION_MS = 900;
export const PILL_TTL_MS = 2500;
export const ARRIVAL_DURATION_MS = 260;
export const LOCAL_MOVE_WINDOW_MS = 1500;
export const BULK_STORM_WINDOW_MS = 250;
export const BULK_STORM_THRESHOLD = 8;

export type LiveSweepTint =
  | 'update'
  | 'created'
  | 'gate_pending'
  | 'gate_approved'
  | 'gate_rejected';

const TINT_SEVERITY: Record<LiveSweepTint, number> = {
  gate_rejected: 5,
  gate_pending: 4,
  gate_approved: 3,
  created: 2,
  update: 1,
};

export interface PendingActivityNote {
  tint: LiveSweepTint;
  label: string;
  count: number;
  arrived: boolean;
  gateLabel?: string | undefined;
  movedToStateName?: string | undefined;
  linkCount: number;
  commentCount: number;
  lastPrimaryLabel: string;
}

export interface ActiveCardSweep {
  seq: number;
  tint: LiveSweepTint;
  startedAt: number;
  endsAt: number;
}

export interface CardRealtimeActivity {
  issueKey: string;
  locked: boolean;
  active: ActiveCardSweep | null;
  pendingNote: PendingActivityNote | null;
  seq: number;
  tint: LiveSweepTint;
  pillLabel: string;
  expiresAt: number;
  arrived: boolean;
  arrivedExpiresAt: number;
}

export interface CardLiveVisualState {
  sweepSeq: number | null;
  sweepPhase: 'a' | 'b' | null;
  tint: LiveSweepTint;
  pillLabel: string | null;
  arrived: boolean;
  isTtlActive: boolean;
}

export interface UseBoardRealtimeActivityOptions {
  projectKey: string;
  issues: readonly BoardIssue[];
  states: readonly BoardWorkflowState[];
  realtimeClient?: RealtimeClient | null | undefined;
}

export interface UseBoardRealtimeActivityResult {
  activityByKey: ReadonlyMap<string, CardLiveVisualState>;
  markLocalMove: (issueKey: string) => void;
  notifySweepComplete: (issueKey: string, seq: number) => void;
  notifyArrivalComplete: (issueKey: string) => void;
}

type ParsedEventKind = 'gate' | 'move' | 'created' | 'link' | 'comment' | 'update';

interface ClassifiedActivityEvent {
  issueKey: string;
  tint: LiveSweepTint;
  label: string;
  kind: ParsedEventKind;
  isGateRevert: boolean;
  isSelfEchoEligible: boolean;
  forceArrival?: boolean | undefined;
  toStateId?: string | undefined;
  toStateName?: string | undefined;
}

const SELF_ECHO_ELIGIBLE_TOPICS = new Set<string>([
  'issue.updated',
  'issue.moved',
  'issue.transitioned',
  'workflow.gate.pending',
  'workflow.gate.dispatch',
  'gate.pending',
]);

const GATE_REJECTED_TOPICS = new Set<string>([
  'issue.transition_rejected',
  'workflow.gate.rejected',
  'workflow.gate.vetoed',
  'workflow.gate.timed_out',
  'workflow.gate.failed',
  'workflow.gate.cancelled',
  'gate.rejected',
  'gate.vetoed',
  'gate.timed_out',
  'gate.failed',
  'gate.cancelled',
]);

const GATE_APPROVED_TOPICS = new Set<string>([
  'workflow.gate.approved',
  'workflow.gate.completed',
  'gate.approved',
]);

const GATE_PENDING_TOPICS = new Set<string>([
  'workflow.gate.pending',
  'workflow.gate.dispatch',
  'workflow.gate.started',
  'gate.pending',
]);

function readString(obj: Record<string, unknown> | null | undefined, ...keys: string[]): string | undefined {
  if (!obj) {
    return undefined;
  }
  for (const key of keys) {
    const val = obj[key];
    if (typeof val === 'string' && val.length > 0) {
      return val;
    }
  }
  return undefined;
}

function asRecord(val: unknown): Record<string, unknown> | null {
  return val !== null && typeof val === 'object' && !Array.isArray(val)
    ? (val as Record<string, unknown>)
    : null;
}

function deriveProjectKeyFromIssueKey(issueKey: string): string | undefined {
  const idx = issueKey.indexOf('-');
  return idx > 0 ? issueKey.slice(0, idx) : undefined;
}

function resolveStateName(
  states: readonly BoardWorkflowState[],
  stateId: string | undefined,
  fallbackName: string | undefined,
): string | undefined {
  if (stateId) {
    const matched = states.find((s) => s.id === stateId);
    if (matched) {
      return matched.name;
    }
  }
  return fallbackName;
}

function classifyEvent(
  topicRaw: string,
  payload: Record<string, unknown>,
  detail: Partial<IssueUpdatedEventDetail> | null,
  states: readonly BoardWorkflowState[],
): ClassifiedActivityEvent | null {
  const topic = topicRaw.toLowerCase();
  const issueKey =
    detail?.issue_key ??
    readString(payload, 'issue_key', 'issueKey', 'key');
  if (!issueKey) {
    return null;
  }

  const activityEventType = (
    detail?.activity_event_type ??
    readString(payload, 'activity_event_type', 'activityEventType') ??
    ''
  ).toUpperCase();

  const isSelfEchoEligible = SELF_ECHO_ELIGIBLE_TOPICS.has(topic);

  if (
    GATE_REJECTED_TOPICS.has(topic) ||
    activityEventType === 'GATE_REJECTED' ||
    activityEventType === 'GATE_TIMED_OUT' ||
    activityEventType === 'GATE_FAILED' ||
    activityEventType === 'GATE_ABORTED_STALE' ||
    activityEventType === 'GATE_CANCELLED'
  ) {
    const fromStateId = readString(payload, 'from_state_id', 'fromStateId');
    const fromStateName = resolveStateName(
      states,
      fromStateId,
      readString(payload, 'from_state', 'from_state_name', 'fromStateName', 'fromState'),
    );
    let label = 'Gate vetoed';
    if (topic.includes('timed_out') || activityEventType === 'GATE_TIMED_OUT') {
      label = 'Gate timed out';
    } else if (topic.includes('cancelled') || activityEventType === 'GATE_ABORTED_STALE' || activityEventType === 'GATE_CANCELLED') {
      label = 'Gate cancelled';
    }
    return {
      issueKey,
      tint: 'gate_rejected',
      label,
      kind: 'gate',
      isGateRevert: true,
      isSelfEchoEligible: false,
      toStateId: fromStateId,
      toStateName: fromStateName,
    };
  }

  if (GATE_APPROVED_TOPICS.has(topic) || activityEventType === 'GATE_APPROVED') {
    const toStateId = detail?.to_state_id ?? readString(payload, 'to_state_id', 'toStateId');
    const toStateName = resolveStateName(
      states,
      toStateId,
      detail?.to_state_name ?? readString(payload, 'to_state_name', 'to_state', 'toStateName', 'toState'),
    );
    return {
      issueKey,
      tint: 'gate_approved',
      label: 'Gate passed',
      kind: 'gate',
      isGateRevert: false,
      isSelfEchoEligible: false,
      toStateId,
      toStateName,
    };
  }

  if (GATE_PENDING_TOPICS.has(topic) || activityEventType === 'GATE_PENDING' || activityEventType === 'GATE_DISPATCHED') {
    const toStateId = detail?.to_state_id ?? readString(payload, 'to_state_id', 'toStateId');
    const toStateName = resolveStateName(
      states,
      toStateId,
      detail?.to_state_name ?? readString(payload, 'to_state_name', 'to_state', 'toStateName', 'toState'),
    );
    return {
      issueKey,
      tint: 'gate_pending',
      label: 'Gate running',
      kind: 'gate',
      isGateRevert: false,
      isSelfEchoEligible,
      toStateId,
      toStateName,
    };
  }

  if (topic === 'issue.created' || activityEventType === 'ISSUE_CREATED') {
    const toStateId = detail?.to_state_id ?? readString(payload, 'to_state_id', 'toStateId', 'state_id');
    const toStateName = resolveStateName(
      states,
      toStateId,
      detail?.to_state_name ?? readString(payload, 'to_state_name', 'to_state', 'toStateName'),
    );
    return {
      issueKey,
      tint: 'created',
      label: 'Created',
      kind: 'created',
      isGateRevert: false,
      isSelfEchoEligible: false,
      toStateId,
      toStateName,
    };
  }

  if (
    topic === 'link.created' ||
    topic === 'link.deleted' ||
    activityEventType === 'LINK_CREATED' ||
    activityEventType === 'LINK_DELETED'
  ) {
    return {
      issueKey,
      tint: 'update',
      label: '1 link',
      kind: 'link',
      isGateRevert: false,
      isSelfEchoEligible: false,
    };
  }

  if (
    topic === 'comment.created' ||
    topic === 'comment.updated' ||
    topic === 'comment.deleted' ||
    activityEventType === 'COMMENT_CREATED' ||
    activityEventType === 'COMMENT_UPDATED' ||
    activityEventType === 'COMMENT_DELETED'
  ) {
    return {
      issueKey,
      tint: 'update',
      label: 'Comment',
      kind: 'comment',
      isGateRevert: false,
      isSelfEchoEligible: false,
    };
  }

  if (
    topic === 'issue.transitioned' ||
    topic === 'issue.moved' ||
    activityEventType === 'ISSUE_STATE_CHANGED' ||
    activityEventType === 'WORK_COMPLETED'
  ) {
    const toStateId = detail?.to_state_id ?? readString(payload, 'to_state_id', 'toStateId', 'state_id');
    const toStateName = resolveStateName(
      states,
      toStateId,
      detail?.to_state_name ?? readString(payload, 'to_state_name', 'to_state', 'toStateName', 'toState'),
    );
    return {
      issueKey,
      tint: 'update',
      label: toStateName ? `Moved to ${toStateName}` : 'Moved',
      kind: 'move',
      isGateRevert: false,
      isSelfEchoEligible: true,
      toStateId,
      toStateName,
    };
  }

  if (topic === 'issue.updated' || topic === 'gate.updated') {
    const toStateId = detail?.to_state_id ?? readString(payload, 'to_state_id', 'toStateId');
    const toStateName = resolveStateName(
      states,
      toStateId,
      detail?.to_state_name ?? readString(payload, 'to_state_name', 'to_state', 'toStateName', 'toState'),
    );
    return {
      issueKey,
      tint: 'update',
      label: 'Updated',
      kind: 'update',
      isGateRevert: false,
      isSelfEchoEligible,
      toStateId,
      toStateName,
    };
  }

  return null;
}

function formatCoalescedLabel(note: Omit<PendingActivityNote, 'label'>): string {
  if (note.gateLabel && note.movedToStateName) {
    return `${note.gateLabel} - Moved to ${note.movedToStateName}`;
  }
  if (note.gateLabel) {
    return note.count > 1 && note.linkCount + note.commentCount > 0
      ? `${note.gateLabel} (+${String(note.count - 1)})`
      : note.gateLabel;
  }
  if (note.movedToStateName) {
    return `Moved to ${note.movedToStateName}`;
  }
  if (note.linkCount > 1 && note.linkCount === note.count) {
    return `+${String(note.linkCount)} links`;
  }
  if (note.commentCount > 1 && note.commentCount === note.count) {
    return `+${String(note.commentCount)} comments`;
  }
  if (note.count > 1) {
    return `+${String(note.count)} updates`;
  }
  return note.lastPrimaryLabel;
}

function mergePendingNote(
  prev: PendingActivityNote | null,
  event: ClassifiedActivityEvent,
  arrived: boolean,
): PendingActivityNote {
  const prevTint = prev?.tint ?? event.tint;
  const nextTint =
    TINT_SEVERITY[event.tint] >= TINT_SEVERITY[prevTint] ? event.tint : prevTint;

  const count = (prev?.count ?? 0) + 1;
  const linkCount = (prev?.linkCount ?? 0) + (event.kind === 'link' ? 1 : 0);
  const commentCount = (prev?.commentCount ?? 0) + (event.kind === 'comment' ? 1 : 0);

  let gateLabel = prev?.gateLabel;
  if (event.kind === 'gate') {
    if (!prev?.gateLabel || TINT_SEVERITY[event.tint] >= TINT_SEVERITY[prevTint]) {
      gateLabel = event.label;
    }
  }

  const movedToStateName =
    event.kind === 'move' || (event.toStateName && arrived)
      ? (event.toStateName ?? prev?.movedToStateName)
      : prev?.movedToStateName;

  const draft: Omit<PendingActivityNote, 'label'> = {
    tint: nextTint,
    count,
    arrived: (prev?.arrived ?? false) || arrived,
    gateLabel,
    movedToStateName,
    linkCount,
    commentCount,
    lastPrimaryLabel: event.label,
  };

  return {
    ...draft,
    label: formatCoalescedLabel(draft),
  };
}

function buildVisualSnapshot(
  entries: Map<string, CardRealtimeActivity>,
  consumedSeqs: Map<string, number>,
  now: number,
): Map<string, CardLiveVisualState> {
  const snapshot = new Map<string, CardLiveVisualState>();
  for (const [key, entry] of entries) {
    const consumed = consumedSeqs.get(key) ?? 0;
    const activeSweep = entry.active && consumed < entry.active.seq ? entry.active : null;
    const sweepSeq = activeSweep ? activeSweep.seq : null;
    const sweepPhase =
      sweepSeq === null ? null : sweepSeq % 2 === 1 ? 'a' : 'b';
    const isTtlActive = now < entry.expiresAt;
    const isArrived = entry.arrived && now < entry.arrivedExpiresAt;

    if (sweepSeq === null && !isTtlActive && !isArrived) {
      continue;
    }

    snapshot.set(key, {
      sweepSeq,
      sweepPhase,
      tint: activeSweep ? activeSweep.tint : entry.tint,
      pillLabel: isTtlActive ? entry.pillLabel : null,
      arrived: isArrived,
      isTtlActive,
    });
  }
  return snapshot;
}

/**
 * Virtualization-safe lock-and-trailing-replay board activity coordinator (KAN-920).
 *
 * Hoists all animation sequences, coalesced pending notes, consumed sweep guards,
 * self-echo suppression, bulk-storm suppression, and a single shared setTimeout reaper
 * inside BoardView so virtualized BoardCard instances contain zero timers and zero
 * animation stacking or scroll-remount replays.
 */
export function useBoardRealtimeActivity({
  projectKey,
  issues,
  states,
  realtimeClient,
}: UseBoardRealtimeActivityOptions): UseBoardRealtimeActivityResult {
  const entriesRef = useRef<Map<string, CardRealtimeActivity>>(new Map());
  const consumedSweepSeqRef = useRef<Map<string, number>>(new Map());
  const recentLocalMoveRef = useRef<Map<string, number>>(new Map());
  const prevIssueStateMapRef = useRef<Map<string, string>>(new Map());
  const hasHydratedRef = useRef<boolean>(false);
  const handledPayloadsRef = useRef<WeakSet<object>>(new WeakSet());
  const stormWindowRef = useRef<Map<string, number>>(new Map());
  const stormSuppressedUntilRef = useRef<number>(0);
  const reaperTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scheduleNextReapRef = useRef<() => void>(() => undefined);
  const statesRef = useRef(states);
  const projectKeyRef = useRef(projectKey);

  useEffect(() => {
    statesRef.current = states;
    projectKeyRef.current = projectKey;
  }, [states, projectKey]);

  const [prevProjectKey, setPrevProjectKey] = useState(projectKey);
  const [activityByKey, setActivityByKey] = useState<ReadonlyMap<string, CardLiveVisualState>>(
    () => new Map(),
  );

  if (prevProjectKey !== projectKey) {
    setPrevProjectKey(projectKey);
    setActivityByKey(new Map());
  }

  const publishSnapshot = useCallback((now: number) => {
    setActivityByKey(buildVisualSnapshot(entriesRef.current, consumedSweepSeqRef.current, now));
  }, []);

  const completeSweepEntry = useCallback(
    (issueKey: string, seq: number, now: number): boolean => {
      const entry = entriesRef.current.get(issueKey);
      if (!entry || !entry.locked || entry.active?.seq !== seq) {
        return false;
      }

      const prevConsumed = consumedSweepSeqRef.current.get(issueKey) ?? 0;
      if (seq > prevConsumed) {
        consumedSweepSeqRef.current.set(issueKey, seq);
      }

      if (entry.pendingNote) {
        const pending = entry.pendingNote;
        entry.pendingNote = null;
        const nextSeq = entry.seq + 1;
        entry.seq = nextSeq;
        entry.locked = true;
        entry.tint = pending.tint;
        entry.pillLabel = pending.label;
        entry.expiresAt = now + PILL_TTL_MS;
        entry.active = {
          seq: nextSeq,
          tint: pending.tint,
          startedAt: now,
          endsAt: now + SWEEP_DURATION_MS,
        };
        if (pending.arrived) {
          entry.arrived = true;
          entry.arrivedExpiresAt = now + ARRIVAL_DURATION_MS;
        }
      } else {
        entry.locked = false;
        entry.active = null;
      }
      return true;
    },
    [],
  );

  const scheduleNextReap = useCallback(() => {
    if (reaperTimerRef.current !== null) {
      clearTimeout(reaperTimerRef.current);
      reaperTimerRef.current = null;
    }

    let nextDeadline = Infinity;
    for (const entry of entriesRef.current.values()) {
      if (entry.locked && entry.active) {
        nextDeadline = Math.min(nextDeadline, entry.active.endsAt);
      }
      if (entry.arrived) {
        nextDeadline = Math.min(nextDeadline, entry.arrivedExpiresAt);
      }
      if (entry.pillLabel) {
        nextDeadline = Math.min(nextDeadline, entry.expiresAt);
      }
    }

    if (!Number.isFinite(nextDeadline)) {
      return;
    }

    const delay = Math.max(0, nextDeadline - Date.now());
    reaperTimerRef.current = setTimeout(() => {
      reaperTimerRef.current = null;
      const now = Date.now();
      let changed = false;

      for (const [key, entry] of entriesRef.current.entries()) {
        if (entry.arrived && now >= entry.arrivedExpiresAt) {
          entry.arrived = false;
          changed = true;
        }
        if (entry.locked && entry.active && now >= entry.active.endsAt) {
          if (completeSweepEntry(key, entry.active.seq, now)) {
            changed = true;
          }
        }
        if (!entry.locked && !entry.arrived && now >= entry.expiresAt) {
          entriesRef.current.delete(key);
          changed = true;
        }
      }

      if (changed) {
        publishSnapshot(now);
      }
      scheduleNextReapRef.current();
    }, delay);
  }, [completeSweepEntry, publishSnapshot]);

  useEffect(() => {
    scheduleNextReapRef.current = scheduleNextReap;
  }, [scheduleNextReap]);

  // Reset per-project hydration state when projectKey changes
  useEffect(() => {
    hasHydratedRef.current = false;
    prevIssueStateMapRef.current.clear();
    entriesRef.current.clear();
    consumedSweepSeqRef.current.clear();
    recentLocalMoveRef.current.clear();
    stormWindowRef.current.clear();
    stormSuppressedUntilRef.current = 0;
    if (reaperTimerRef.current !== null) {
      clearTimeout(reaperTimerRef.current);
      reaperTimerRef.current = null;
    }
  }, [projectKey]);

  // Unconditional unmount cleanup
  useEffect(() => {
    return () => {
      if (reaperTimerRef.current !== null) {
        clearTimeout(reaperTimerRef.current);
        reaperTimerRef.current = null;
      }
    };
  }, []);

  const isRecentLocalMove = useCallback((issueKey: string, now: number): boolean => {
    const expiresAt = recentLocalMoveRef.current.get(issueKey);
    if (expiresAt === undefined) {
      return false;
    }
    if (now >= expiresAt) {
      recentLocalMoveRef.current.delete(issueKey);
      return false;
    }
    return true;
  }, []);

  const recordStormCardAndCheckSuppressed = useCallback((issueKey: string, now: number): boolean => {
    for (const [k, ts] of stormWindowRef.current.entries()) {
      if (now - ts > BULK_STORM_WINDOW_MS) {
        stormWindowRef.current.delete(k);
      }
    }
    stormWindowRef.current.set(issueKey, now);

    if (now < stormSuppressedUntilRef.current) {
      return true;
    }
    if (stormWindowRef.current.size > BULK_STORM_THRESHOLD) {
      stormSuppressedUntilRef.current = now + BULK_STORM_WINDOW_MS;
      // Clear pending trailing queues so storm waves cannot replay
      for (const entry of entriesRef.current.values()) {
        entry.pendingNote = null;
      }
      return true;
    }
    return false;
  }, []);

  const applyEventForCard = useCallback(
    (event: ClassifiedActivityEvent, now: number) => {
      if (event.isSelfEchoEligible && isRecentLocalMove(event.issueKey, now)) {
        if (event.toStateId) {
          prevIssueStateMapRef.current.set(event.issueKey, event.toStateId);
        }
        return;
      }

      const prevTrackedStateId = prevIssueStateMapRef.current.get(event.issueKey);
      const isCrossColumnMove =
        Boolean(event.toStateId) &&
        prevTrackedStateId !== undefined &&
        prevTrackedStateId !== event.toStateId;

      if (event.toStateId) {
        prevIssueStateMapRef.current.set(event.issueKey, event.toStateId);
        hasHydratedRef.current = true;
      }

      if (recordStormCardAndCheckSuppressed(event.issueKey, now)) {
        return;
      }

      const shouldArrive =
        !event.isGateRevert &&
        (Boolean(event.forceArrival) || isCrossColumnMove || event.kind === 'created');

      const existing = entriesRef.current.get(event.issueKey);

      if (existing?.locked) {
        existing.pendingNote = mergePendingNote(existing.pendingNote, event, shouldArrive);
        if (shouldArrive) {
          existing.arrived = true;
          existing.arrivedExpiresAt = now + ARRIVAL_DURATION_MS;
        }
        publishSnapshot(now);
        scheduleNextReap();
        return;
      }

      const nextSeq = (existing?.seq ?? 0) + 1;
      const entry: CardRealtimeActivity = {
        issueKey: event.issueKey,
        locked: true,
        active: {
          seq: nextSeq,
          tint: event.tint,
          startedAt: now,
          endsAt: now + SWEEP_DURATION_MS,
        },
        pendingNote: null,
        seq: nextSeq,
        tint: event.tint,
        pillLabel: event.label,
        expiresAt: now + PILL_TTL_MS,
        arrived: shouldArrive,
        arrivedExpiresAt: shouldArrive ? now + ARRIVAL_DURATION_MS : 0,
      };
      entriesRef.current.set(event.issueKey, entry);
      publishSnapshot(now);
      scheduleNextReap();
    },
    [isRecentLocalMove, publishSnapshot, recordStormCardAndCheckSuppressed, scheduleNextReap],
  );

  const handleIncomingSignal = useCallback(
    (
      topic: string,
      payload: Record<string, unknown>,
      detail: Partial<IssueUpdatedEventDetail> | null,
    ) => {
      const now = Date.now();
      const lowerTopic = topic.toLowerCase();

      if (detail?.resync_required === true || lowerTopic === 'resync_required') {
        stormSuppressedUntilRef.current = now + BULK_STORM_WINDOW_MS;
        for (const entry of entriesRef.current.values()) {
          entry.pendingNote = null;
        }
        return;
      }

      const currentProjectKey = projectKeyRef.current;
      const explicitProjectKey =
        detail?.project_key ??
        readString(payload, 'project_key', 'projectKey');
      const issueKeyHint =
        detail?.issue_key ??
        readString(payload, 'issue_key', 'issueKey', 'key');
      const eventProjectKey =
        explicitProjectKey ?? (issueKeyHint ? deriveProjectKeyFromIssueKey(issueKeyHint) : undefined);

      if (currentProjectKey && eventProjectKey && eventProjectKey !== currentProjectKey) {
        return;
      }

      const classified = classifyEvent(topic, payload, detail, statesRef.current);
      if (!classified) {
        return;
      }

      applyEventForCard(classified, now);
    },
    [applyEventForCard],
  );

  // Listen to window kb:issue-updated CustomEvents (from bindQueryInvalidation, TableView, IssueSurface, tests)
  useEffect(() => {
    const onIssueUpdated = (event: Event): void => {
      if (!(event instanceof CustomEvent) || event.detail == null) {
        return;
      }
      const detailRecord = asRecord(event.detail);
      if (!detailRecord) {
        return;
      }
      const detail = detailRecord as Partial<IssueUpdatedEventDetail>;
      const payload = asRecord(detail.payload) ?? detailRecord;
      if (detail.payload && typeof detail.payload === 'object') {
        if (handledPayloadsRef.current.has(detail.payload)) {
          return;
        }
        handledPayloadsRef.current.add(detail.payload);
      }

      const topic =
        readString(detailRecord, 'topic', 'type') ??
        (detail.resync_required ? 'resync_required' : 'issue.updated');
      handleIncomingSignal(topic, payload, detail);
    };

    window.addEventListener('kb:issue-updated', onIssueUpdated);
    return () => {
      window.removeEventListener('kb:issue-updated', onIssueUpdated);
    };
  }, [handleIncomingSignal]);

  // Listen directly to realtimeClient when passed to BoardView without RealtimeProvider
  useEffect(() => {
    if (!realtimeClient) {
      return undefined;
    }
    return realtimeClient.onEvent((event: RealtimeEvent) => {
      const payloadObj = asRecord(event.payload);
      if (payloadObj) {
        if (handledPayloadsRef.current.has(payloadObj)) {
          return;
        }
        handledPayloadsRef.current.add(payloadObj);
      }
      handleIncomingSignal(event.type, payloadObj ?? {}, null);
    });
  }, [realtimeClient, handleIncomingSignal]);

  // Detect issue creation or cross-column state shifts from issues prop/query updates post-hydration
  useEffect(() => {
    if (!hasHydratedRef.current) {
      if (issues.length > 0) {
        const seeded = new Map<string, string>();
        for (const issue of issues) {
          seeded.set(issue.key, issue.state_id);
        }
        prevIssueStateMapRef.current = seeded;
        hasHydratedRef.current = true;
      }
      return;
    }

    const now = Date.now();
    const prevMap = prevIssueStateMapRef.current;
    const nextMap = new Map<string, string>();
    const pendingEvents: ClassifiedActivityEvent[] = [];

    for (const issue of issues) {
      nextMap.set(issue.key, issue.state_id);
      const prevStateId = prevMap.get(issue.key);
      if (prevStateId === undefined) {
        if (!isRecentLocalMove(issue.key, now)) {
          const stName = resolveStateName(statesRef.current, issue.state_id, issue.state?.name);
          pendingEvents.push({
            issueKey: issue.key,
            tint: 'created',
            label: 'Created',
            kind: 'created',
            isGateRevert: false,
            isSelfEchoEligible: false,
            toStateId: issue.state_id,
            toStateName: stName,
          });
        }
      } else if (prevStateId !== issue.state_id) {
        if (!isRecentLocalMove(issue.key, now)) {
          const stName = resolveStateName(statesRef.current, issue.state_id, issue.state?.name);
          const isGateRevert =
            issue.gate_status === 'rejected' ||
            issue.latest_gate_verdict?.decision === 'reject';
          pendingEvents.push({
            issueKey: issue.key,
            tint: isGateRevert ? 'gate_rejected' : 'update',
            label: isGateRevert
              ? (stName ? `Gate vetoed - Moved to ${stName}` : 'Gate vetoed')
              : (stName ? `Moved to ${stName}` : 'Moved'),
            kind: isGateRevert ? 'gate' : 'move',
            isGateRevert,
            isSelfEchoEligible: !isGateRevert,
            forceArrival: !isGateRevert,
            toStateId: issue.state_id,
            toStateName: stName,
          });
        }
      }
    }

    // Apply prevIssueStateMapRef first before storm check so cards always stay synced
    prevIssueStateMapRef.current = nextMap;

    if (pendingEvents.length > BULK_STORM_THRESHOLD) {
      stormSuppressedUntilRef.current = now + BULK_STORM_WINDOW_MS;
      for (const entry of entriesRef.current.values()) {
        entry.pendingNote = null;
      }
      return;
    }

    for (const ev of pendingEvents) {
      applyEventForCard(ev, now);
    }
  }, [issues, applyEventForCard, isRecentLocalMove]);

  const markLocalMove = useCallback((issueKey: string) => {
    const now = Date.now();
    recentLocalMoveRef.current.set(issueKey, now + LOCAL_MOVE_WINDOW_MS);
  }, []);

  const notifySweepComplete = useCallback(
    (issueKey: string, seq: number) => {
      const now = Date.now();
      if (completeSweepEntry(issueKey, seq, now)) {
        publishSnapshot(now);
        scheduleNextReap();
      }
    },
    [completeSweepEntry, publishSnapshot, scheduleNextReap],
  );

  const notifyArrivalComplete = useCallback(
    (issueKey: string) => {
      const entry = entriesRef.current.get(issueKey);
      if (!entry?.arrived) {
        return;
      }
      entry.arrived = false;
      publishSnapshot(Date.now());
      scheduleNextReap();
    },
    [publishSnapshot, scheduleNextReap],
  );

  return {
    activityByKey,
    markLocalMove,
    notifySweepComplete,
    notifyArrivalComplete,
  };
}
