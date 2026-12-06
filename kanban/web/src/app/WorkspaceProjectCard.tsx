// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
/**
 * Draggable, keyboard- and touch-reorderable Workspace Home Project Card (KAN-623).
 * Uses @atlaskit/pragmatic-drag-and-drop/element/adapter with an isolated 6-dot grip handle
 * that never triggers stretched-link navigation.
 */

import React, { useEffect, useRef, type JSX } from 'react';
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
  registerHandleRef,
  draggableFactory = draggable,
  dropTargetFactory = dropTargetForElements,
}: WorkspaceProjectCardProps): JSX.Element {
  const cardRef = useRef<HTMLElement | null>(null);
  const handleRef = useRef<HTMLButtonElement | null>(null);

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
  }, [proj.identifier, index, onDropEdgeChange, draggableFactory, dropTargetFactory]);

  const cardClasses = [
    'kb-project-card',
    isDragging ? 'kb-project-card--dragging' : '',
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
              onPointerDown={(e) => {
                e.stopPropagation();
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
          <span className="kb-project-card-key">
            {proj.identifier}
          </span>
        </div>
        <p className="kb-project-card-desc">
          {proj.description_markdown && proj.description_markdown.length > 0
            ? proj.description_markdown
            : 'Project workspace for issues, cycles, and docs.'}
        </p>
      </div>

      {total > 1 && (
        <div
          className="kb-project-card-touch-reorder"
          role="group"
          aria-label={`Reorder ${proj.name}`}
          data-testid={`project-card-touch-reorder-${proj.identifier}`}
        >
          <button
            type="button"
            className="kb-project-card-touch-btn"
            data-testid={`project-card-move-top-${proj.identifier}`}
            disabled={index === 0}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onMoveAction(proj.identifier, 'top');
            }}
          >
            Move to top
          </button>
          <button
            type="button"
            className="kb-project-card-touch-btn"
            data-testid={`project-card-move-earlier-${proj.identifier}`}
            disabled={index === 0}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onMoveAction(proj.identifier, 'earlier');
            }}
          >
            Move earlier
          </button>
          <button
            type="button"
            className="kb-project-card-touch-btn"
            data-testid={`project-card-move-later-${proj.identifier}`}
            disabled={index === total - 1}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onMoveAction(proj.identifier, 'later');
            }}
          >
            Move later
          </button>
        </div>
      )}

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
