// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
/**
 * Draggable, keyboard- and touch-reorderable Workspace Home Project Card (KAN-623, KAN-633).
 * Uses @atlaskit/pragmatic-drag-and-drop/element/adapter for desktop pointer/mouse DnD
 * plus native Pointer Events on the top-right 6-dot handle for mobile/pen touch-drag
 * and compact 44px up/down reorder buttons that never trigger stretched-link navigation.
 */

import React, { useCallback, useEffect, useRef, useState, type JSX } from 'react';
import { Link } from 'react-router';
import {
  draggable,
  dropTargetForElements,
} from '@atlaskit/pragmatic-drag-and-drop/element/adapter';
import { EntityAvatar, type EntityIconType } from '../components/entity/EntityAvatar';
import type { CreatedProject } from '../features/projects/CreateProjectModal';
import type { ProjectEffectiveFeatures } from '../features/feature-toggles/featureToggles';
import type { ProjectDropEdge, ProjectMoveAction } from './workspaceProjectOrder';

export type WorkspaceHomeProject = CreatedProject & {
  readonly icon_type?: EntityIconType | null | undefined;
  readonly icon_emoji?: string | null | undefined;
  readonly icon_url?: string | null | undefined;
};

export const WORKSPACE_PROJECT_CARD_DND_TYPE = 'workspace-project-card';

const TOUCH_DRAG_THRESHOLD_PX = 6;
const AUTO_SCROLL_EDGE_PX = 56;
const AUTO_SCROLL_MAX_STEP_PX = 16;

interface TouchDragSession {
  pointerId: number;
  startX: number;
  startY: number;
  activated: boolean;
  activeTargetKey: string | null;
  activeEdge: ProjectDropEdge | null;
}

function isTouchOrPenPointer(pointerType: string): boolean {
  return pointerType === 'touch' || pointerType === 'pen';
}

function findDropTargetCard(
  clientX: number,
  clientY: number,
  sourceKey: string,
): { card: HTMLElement; targetKey: string } | null {
  if (typeof document.elementFromPoint === 'function') {
    const el = document.elementFromPoint(clientX, clientY);
    const directCard = el?.closest('[data-project-key]') as HTMLElement | null;
    const directKey = directCard?.getAttribute('data-project-key');
    if (directCard && directKey && directKey !== sourceKey) {
      return { card: directCard, targetKey: directKey };
    }
  }

  const cards = document.querySelectorAll<HTMLElement>('[data-project-key]');
  for (const card of cards) {
    const key = card.getAttribute('data-project-key');
    if (!key || key === sourceKey) {
      continue;
    }
    const rect = card.getBoundingClientRect();
    if (
      rect.width > 0 &&
      rect.height > 0 &&
      clientX >= rect.left &&
      clientX <= rect.right &&
      clientY >= rect.top &&
      clientY <= rect.bottom
    ) {
      return { card, targetKey: key };
    }
  }

  return null;
}

function autoScrollCanvasNearEdges(cardEl: HTMLElement | null, clientY: number): void {
  const scrollEl = cardEl?.closest('.kb-main-canvas') as HTMLElement | null;
  if (!scrollEl) {
    return;
  }
  const rect = scrollEl.getBoundingClientRect();
  if (rect.height <= 0) {
    return;
  }
  if (clientY < rect.top + AUTO_SCROLL_EDGE_PX) {
    const ratio = Math.min(1, Math.max(0.15, (rect.top + AUTO_SCROLL_EDGE_PX - clientY) / AUTO_SCROLL_EDGE_PX));
    scrollEl.scrollTop = Math.max(0, scrollEl.scrollTop - Math.ceil(ratio * AUTO_SCROLL_MAX_STEP_PX));
  } else if (clientY > rect.bottom - AUTO_SCROLL_EDGE_PX) {
    const ratio = Math.min(1, Math.max(0.15, (clientY - (rect.bottom - AUTO_SCROLL_EDGE_PX)) / AUTO_SCROLL_EDGE_PX));
    const maxScroll = Math.max(0, scrollEl.scrollHeight - scrollEl.clientHeight);
    scrollEl.scrollTop = Math.min(maxScroll, scrollEl.scrollTop + Math.ceil(ratio * AUTO_SCROLL_MAX_STEP_PX));
  }
}

export const EMPTY_PROJECT_DESCRIPTION = 'No description added yet.';

/**
 * Safely render inline backtick code spans as React <code> elements without
 * dangerouslySetInnerHTML. Unmatched backticks stay plain escaped text, and
 * any HTML tags inside or outside backticks remain inert React text nodes.
 */
export function renderInlineBackticks(text: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  let cursor = 0;
  let partIndex = 0;

  while (cursor < text.length) {
    const openIdx = text.indexOf('`', cursor);
    if (openIdx === -1) {
      nodes.push(text.slice(cursor));
      break;
    }

    let tickEnd = openIdx;
    while (tickEnd < text.length && text[tickEnd] === '`') {
      tickEnd += 1;
    }
    const tickStr = text.slice(openIdx, tickEnd);

    let searchFrom = tickEnd;
    let closeIdx = -1;
    while (searchFrom < text.length) {
      const candidate = text.indexOf(tickStr, searchFrom);
      if (candidate === -1) {
        break;
      }
      const candidateEnd = candidate + tickStr.length;
      if (text[candidateEnd] === '`') {
        let skipEnd = candidateEnd;
        while (skipEnd < text.length && text[skipEnd] === '`') {
          skipEnd += 1;
        }
        searchFrom = skipEnd;
        continue;
      }
      closeIdx = candidate;
      break;
    }

    if (closeIdx === -1) {
      nodes.push(text.slice(cursor, tickEnd));
      cursor = tickEnd;
      continue;
    }

    if (openIdx > cursor) {
      nodes.push(text.slice(cursor, openIdx));
    }
    const rawCode = text.slice(tickEnd, closeIdx);
    const codeContent =
      rawCode.length >= 2 &&
      rawCode.startsWith(' ') &&
      rawCode.endsWith(' ') &&
      rawCode.trim().length > 0
        ? rawCode.slice(1, -1)
        : rawCode;

    nodes.push(
      <code key={`code-${String(partIndex)}`} className="kb-project-card-code">
        {codeContent}
      </code>,
    );
    partIndex += 1;
    cursor = closeIdx + tickStr.length;
  }

  return nodes;
}

export interface WorkspaceProjectCardProps {
  proj: WorkspaceHomeProject;
  index: number;
  total: number;
  projEffective: ProjectEffectiveFeatures;
  defaultRoute: string;
  canSeeSettings: boolean;
  isDragging: boolean;
  dropEdge: ProjectDropEdge | null;
  onDropEdgeChange: (projectKey: string, edge: ProjectDropEdge | null) => void;
  onMoveAction: (projectKey: string, action: ProjectMoveAction) => void;
  onDragStateChange?: ((projectKey: string, dragging: boolean) => void) | undefined;
  onReorderDrop?: ((sourceKey: string, targetKey: string, edge: ProjectDropEdge) => void) | undefined;
  registerHandleRef: (projectKey: string, el: HTMLButtonElement | null) => void;
  draggableFactory?: typeof draggable | undefined;
  dropTargetFactory?: typeof dropTargetForElements | undefined;
}

/**
 * Determine whether pointer coordinates fall on the 'before' or 'after' half of a card.
 * Switches automatically between vertical axis (single-column / narrow) and horizontal axis (grid).
 */
export function computeProjectCardDropEdge(
  element: Element,
  clientX: number,
  clientY: number,
): ProjectDropEdge {
  const rect = element.getBoundingClientRect();
  const parentRect = element.parentElement?.getBoundingClientRect();
  const isSingleColumn =
    (typeof window !== 'undefined' && window.innerWidth <= 767) ||
    (parentRect !== undefined && parentRect.width > 0 && parentRect.width - rect.width < 64);
  if (isSingleColumn) {
    return clientY < rect.top + rect.height / 2 ? 'before' : 'after';
  }
  return clientX < rect.left + rect.width / 2 ? 'before' : 'after';
}

export function WorkspaceProjectCard({
  proj,
  index,
  total,
  projEffective,
  defaultRoute,
  canSeeSettings,
  isDragging,
  dropEdge,
  onDropEdgeChange,
  onMoveAction,
  onDragStateChange,
  onReorderDrop,
  registerHandleRef,
  draggableFactory = draggable,
  dropTargetFactory = dropTargetForElements,
}: WorkspaceProjectCardProps): JSX.Element {
  const cardRef = useRef<HTMLElement | null>(null);
  const handleRef = useRef<HTMLButtonElement | null>(null);
  const touchDragRef = useRef<TouchDragSession | null>(null);
  const [localTouchDragging, setLocalTouchDragging] = useState(false);

  useEffect(() => {
    const cardEl = cardRef.current;
    const handleEl = handleRef.current;
    /* v8 ignore start */
    if (!cardEl || !handleEl) {
      return undefined;
    }
    /* v8 ignore stop */

    const cleanupDraggable = draggableFactory({
      element: cardEl,
      dragHandle: handleEl,
      getInitialData: () => ({
        type: WORKSPACE_PROJECT_CARD_DND_TYPE,
        projectKey: proj.identifier,
        index,
      }),
    });

    const cleanupDropTarget = dropTargetFactory({
      element: cardEl,
      canDrop: ({ source }) =>
        source.data.type === WORKSPACE_PROJECT_CARD_DND_TYPE &&
        source.data.projectKey !== proj.identifier,
      getData: ({ input, element }) => ({
        type: WORKSPACE_PROJECT_CARD_DND_TYPE,
        projectKey: proj.identifier,
        edge: computeProjectCardDropEdge(element, input.clientX, input.clientY),
      }),
      onDragEnter: ({ self }) => {
        const edge = self.data.edge === 'after' ? 'after' : 'before';
        onDropEdgeChange(proj.identifier, edge);
      },
      onDrag: ({ self }) => {
        const edge = self.data.edge === 'after' ? 'after' : 'before';
        onDropEdgeChange(proj.identifier, edge);
      },
      onDragLeave: () => {
        onDropEdgeChange(proj.identifier, null);
      },
      onDrop: () => {
        onDropEdgeChange(proj.identifier, null);
      },
    });

    return () => {
      cleanupDraggable();
      cleanupDropTarget();
    };
  }, [proj.identifier, index, total, onDropEdgeChange, draggableFactory, dropTargetFactory]);

  useEffect(() => {
    return () => {
      const session = touchDragRef.current;
      if (session?.activeTargetKey) {
        onDropEdgeChange(session.activeTargetKey, null);
      }
      if (session?.activated) {
        onDragStateChange?.(proj.identifier, false);
      }
      touchDragRef.current = null;
    };
  }, [proj.identifier, onDropEdgeChange, onDragStateChange]);

  const finishTouchDrag = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>, commit: boolean): void => {
      const session = touchDragRef.current;
      if (session?.pointerId !== e.pointerId) {
        return;
      }
      touchDragRef.current = null;

      try {
        if (
          typeof e.currentTarget.hasPointerCapture === 'function' &&
          e.currentTarget.hasPointerCapture(e.pointerId)
        ) {
          e.currentTarget.releasePointerCapture(e.pointerId);
        }
      } catch {
        // Ignore release errors when pointer capture was already cleared
      }

      if (session.activeTargetKey) {
        onDropEdgeChange(session.activeTargetKey, null);
      }

      if (session.activated) {
        e.preventDefault();
        e.stopPropagation();
        setLocalTouchDragging(false);
        onDragStateChange?.(proj.identifier, false);
        if (commit && session.activeTargetKey && session.activeEdge) {
          onReorderDrop?.(proj.identifier, session.activeTargetKey, session.activeEdge);
        }
      }
    },
    [proj.identifier, onDropEdgeChange, onDragStateChange, onReorderDrop],
  );

  const handlePointerDown = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>): void => {
      e.stopPropagation();
      if (!isTouchOrPenPointer(e.pointerType) || total <= 1 || !e.isPrimary) {
        return;
      }
      try {
        if (typeof e.currentTarget.setPointerCapture === 'function') {
          e.currentTarget.setPointerCapture(e.pointerId);
        }
      } catch {
        // Ignore capture errors in headless or synthetic test environments
      }
      touchDragRef.current = {
        pointerId: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        activated: false,
        activeTargetKey: null,
        activeEdge: null,
      };
    },
    [total],
  );

  const handlePointerMove = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>): void => {
      const session = touchDragRef.current;
      if (session?.pointerId !== e.pointerId) {
        return;
      }

      if (!session.activated) {
        const dist = Math.hypot(e.clientX - session.startX, e.clientY - session.startY);
        if (dist < TOUCH_DRAG_THRESHOLD_PX) {
          return;
        }
        session.activated = true;
        setLocalTouchDragging(true);
        onDragStateChange?.(proj.identifier, true);
      }

      e.preventDefault();
      e.stopPropagation();
      autoScrollCanvasNearEdges(cardRef.current, e.clientY);

      const hit = findDropTargetCard(e.clientX, e.clientY, proj.identifier);
      if (!hit) {
        if (session.activeTargetKey !== null) {
          onDropEdgeChange(session.activeTargetKey, null);
          session.activeTargetKey = null;
          session.activeEdge = null;
        }
        return;
      }

      const edge = computeProjectCardDropEdge(hit.card, e.clientX, e.clientY);
      if (session.activeTargetKey && session.activeTargetKey !== hit.targetKey) {
        onDropEdgeChange(session.activeTargetKey, null);
      }
      if (session.activeTargetKey !== hit.targetKey || session.activeEdge !== edge) {
        session.activeTargetKey = hit.targetKey;
        session.activeEdge = edge;
        onDropEdgeChange(hit.targetKey, edge);
      }
    },
    [proj.identifier, onDragStateChange, onDropEdgeChange],
  );

  const cardClasses = [
    'kb-project-card',
    isDragging || localTouchDragging ? 'kb-project-card--dragging' : '',
    dropEdge === 'before' ? 'kb-project-card--drop-before' : '',
    dropEdge === 'after' ? 'kb-project-card--drop-after' : '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <article
      ref={cardRef}
      data-testid={`project-card-${proj.identifier}`}
      data-project-key={proj.identifier}
      className={cardClasses}
    >
      <div>
        <div className="kb-project-card-header">
          <div className="kb-project-card-identity">
            <EntityAvatar
              name={proj.name}
              identifier={proj.identifier}
              iconType={proj.icon_type}
              iconEmoji={proj.icon_emoji}
              iconUrl={proj.icon_url}
              size="md"
              testId={`project-card-avatar-${proj.identifier}`}
            />
            <h2 className="kb-project-card-title">
              <Link
                to={defaultRoute}
                className="kb-project-card-stretched-link"
              >
                {proj.name}
              </Link>
            </h2>
          </div>
          <div className="kb-project-card-header-actions">
            <span className="kb-project-card-key">
              {proj.identifier}
            </span>
            {total > 1 && (
              <div
                className="kb-project-card-reorder-controls"
                role="group"
                aria-label={`Reorder ${proj.name}`}
                data-testid={`project-card-reorder-controls-${proj.identifier}`}
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                }}
                onKeyDown={(e) => {
                  e.stopPropagation();
                }}
                onPointerDown={(e) => {
                  e.stopPropagation();
                }}
              >
                <button
                  type="button"
                  className="kb-project-card-touch-btn"
                  data-testid={`project-card-move-up-${proj.identifier}`}
                  aria-label={`Move ${proj.name} up`}
                  disabled={index === 0}
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    onMoveAction(proj.identifier, 'earlier');
                  }}
                >
                  <svg
                    aria-hidden="true"
                    width="16"
                    height="16"
                    viewBox="0 0 16 16"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.75"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M4 10l4-4 4 4" />
                  </svg>
                </button>
                <button
                  type="button"
                  className="kb-project-card-touch-btn"
                  data-testid={`project-card-move-down-${proj.identifier}`}
                  aria-label={`Move ${proj.name} down`}
                  disabled={index === total - 1}
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    onMoveAction(proj.identifier, 'later');
                  }}
                >
                  <svg
                    aria-hidden="true"
                    width="16"
                    height="16"
                    viewBox="0 0 16 16"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.75"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M4 6l4 4 4-4" />
                  </svg>
                </button>
                <button
                  ref={(el) => {
                    handleRef.current = el;
                    registerHandleRef(proj.identifier, el);
                  }}
                  type="button"
                  className="kb-project-card-drag-handle"
                  data-testid={`project-card-drag-handle-${proj.identifier}`}
                  aria-label={`Reorder ${proj.name}, position ${String(index + 1)} of ${String(total)}. Use Arrow keys or Home to move.`}
                  title="Drag to reorder or use Arrow keys / Home"
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                  }}
                  onMouseDown={(e) => {
                    e.stopPropagation();
                  }}
                  onPointerDown={handlePointerDown}
                  onPointerMove={handlePointerMove}
                  onPointerUp={(e) => {
                    finishTouchDrag(e, true);
                  }}
                  onPointerCancel={(e) => {
                    finishTouchDrag(e, false);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
                      e.preventDefault();
                      e.stopPropagation();
                      onMoveAction(proj.identifier, 'earlier');
                    } else if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
                      e.preventDefault();
                      e.stopPropagation();
                      onMoveAction(proj.identifier, 'later');
                    } else if (e.key === 'Home') {
                      e.preventDefault();
                      e.stopPropagation();
                      onMoveAction(proj.identifier, 'top');
                    } else if (e.key === 'End') {
                      e.preventDefault();
                      e.stopPropagation();
                      onMoveAction(proj.identifier, 'bottom');
                    }
                  }}
                >
                  <svg
                    aria-hidden="true"
                    width="14"
                    height="14"
                    viewBox="0 0 14 14"
                    fill="currentColor"
                  >
                    <circle cx="4.5" cy="3" r="1.25" />
                    <circle cx="9.5" cy="3" r="1.25" />
                    <circle cx="4.5" cy="7" r="1.25" />
                    <circle cx="9.5" cy="7" r="1.25" />
                    <circle cx="4.5" cy="11" r="1.25" />
                    <circle cx="9.5" cy="11" r="1.25" />
                  </svg>
                </button>
              </div>
            )}
          </div>
        </div>
        <p className="kb-project-card-desc">
          {proj.description_markdown && proj.description_markdown.trim().length > 0
            ? renderInlineBackticks(proj.description_markdown)
            : EMPTY_PROJECT_DESCRIPTION}
        </p>
      </div>

      <div className="kb-project-card-links">
        <Link
          to={`/projects/${proj.identifier}/issues`}
          className="kb-project-card-primary-link"
        >
          Work Items →
        </Link>
        {projEffective.board && (
          <Link
            to={`/projects/${proj.identifier}/board`}
            className="kb-project-card-secondary-link"
          >
            Board
          </Link>
        )}
        {projEffective.project_stickies && (
          <Link
            to={`/projects/${proj.identifier}/overview`}
            className="kb-project-card-secondary-link"
          >
            Stickies
          </Link>
        )}
        {projEffective.project_docs && (
          <Link
            to={`/projects/${proj.identifier}/docs`}
            className="kb-project-card-secondary-link"
          >
            Docs
          </Link>
        )}
        {canSeeSettings && (
          <Link
            to={`/projects/${proj.identifier}/settings`}
            className="kb-project-card-secondary-link"
          >
            Settings
          </Link>
        )}
      </div>
    </article>
  );
}
