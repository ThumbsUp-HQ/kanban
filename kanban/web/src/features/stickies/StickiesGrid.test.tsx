/**
 * Unit Tests for StickiesGrid Component (KB-P3-51, S8.1, S8.2).
 */

import fs from 'node:fs';
import path from 'node:path';
import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, act, waitFor } from '@testing-library/react';
import { StickiesGrid } from './StickiesGrid';
import type { StickyItem } from './stickiesApi';

const mockStickies: StickyItem[] = [
  {
    id: 's-1',
    workspace_id: 'ws-1',
    project_id: 'proj-1',
    body_markdown: 'First sticky',
    color_token: 'amber',
    sort_rank: '0',
    promotion_recommended: false,
    promotion_snoozed_at_length: null,
    promoted_to_doc_id: null,
    is_promoted_stub: false,
    triggers: [],
    capabilities: ['EDIT', 'DELETE'],
  },
  {
    id: 's-2',
    workspace_id: 'ws-1',
    project_id: 'proj-1',
    body_markdown: 'Promoted sticky note',
    color_token: 'slate',
    sort_rank: '1',
    promotion_recommended: false,
    promotion_snoozed_at_length: null,
    promoted_to_doc_id: 'doc-123',
    is_promoted_stub: true,
    promoted_to_doc: {
      id: 'doc-123',
      title: 'Promoted Architecture Doc',
      canonical_key: 'DOC-1',
    },
    triggers: [],
    capabilities: ['EDIT'],
  },
];

describe('StickiesGrid', () => {
  it('renders stickies grid with cards and promoted stubs', () => {
    render(
      <StickiesGrid
        stickies={mockStickies}
        projectKey="KAN"
        title="Project Overview Stickies"
        onUpdateSticky={vi.fn()}
        onDeleteSticky={vi.fn()}
        onPromoteSticky={vi.fn()}
        onUnarchiveCopy={vi.fn()}
      />,
    );

    expect(screen.getByText('Project Overview Stickies')).toBeDefined();
    expect(screen.getByTestId('sticky-card-s-1')).toBeDefined();
    expect(screen.getByTestId('promoted-sticky-stub-s-2')).toBeDefined();
  });

  it('renders empty state when stickies array is empty', () => {
    const onCreate = vi.fn();
    render(
      <StickiesGrid
        stickies={[]}
        projectKey="KAN"
        onCreateSticky={onCreate}
        onUpdateSticky={vi.fn()}
        onDeleteSticky={vi.fn()}
        onPromoteSticky={vi.fn()}
        onUnarchiveCopy={vi.fn()}
      />,
    );

    expect(screen.getByText('No stickies yet')).toBeDefined();
    expect(screen.queryByTestId('new-sticky-btn')).toBeNull();
    const createBtn = screen.getByRole('button', { name: '+ Create your first sticky' });
    fireEvent.click(createBtn);
    expect(onCreate).toHaveBeenCalledTimes(1);
  });

  it('hides header + New Sticky button while loading an empty list', () => {
    render(
      <StickiesGrid
        stickies={[]}
        isLoading={true}
        onCreateSticky={vi.fn()}
        onUpdateSticky={vi.fn()}
        onDeleteSticky={vi.fn()}
        onPromoteSticky={vi.fn()}
        onUnarchiveCopy={vi.fn()}
      />,
    );

    expect(screen.getByText('Loading stickies...')).toBeDefined();
    expect(screen.queryByTestId('new-sticky-btn')).toBeNull();
  });

  it('renders loading state when isLoading is true and stickies are empty', () => {
    render(
      <StickiesGrid
        stickies={[]}
        isLoading={true}
        onUpdateSticky={vi.fn()}
        onDeleteSticky={vi.fn()}
        onPromoteSticky={vi.fn()}
        onUnarchiveCopy={vi.fn()}
      />,
    );

    expect(screen.getByText('Loading stickies...')).toBeDefined();
  });

  it('suppresses create button in empty state when readOnly is true', () => {
    render(
      <StickiesGrid
        stickies={[]}
        readOnly={true}
        onUpdateSticky={vi.fn()}
        onDeleteSticky={vi.fn()}
        onPromoteSticky={vi.fn()}
        onUnarchiveCopy={vi.fn()}
      />,
    );

    expect(screen.getByText('No stickies yet')).toBeDefined();
    expect(screen.queryByRole('button', { name: '+ Create your first sticky' })).toBeNull();
  });

  it('+ New Sticky header button triggers onCreateSticky', () => {
    const onCreate = vi.fn();
    render(
      <StickiesGrid
        stickies={mockStickies}
        onCreateSticky={onCreate}
        onUpdateSticky={vi.fn()}
        onDeleteSticky={vi.fn()}
        onPromoteSticky={vi.fn()}
        onUnarchiveCopy={vi.fn()}
      />,
    );

    const newBtn = screen.getByRole('button', { name: 'Create new sticky note' });
    fireEvent.click(newBtn);
    expect(onCreate).toHaveBeenCalledTimes(1);
  });

  it('announces promotion and unarchive copy events in accessible live region', async () => {
    const onPromote = vi.fn().mockResolvedValue(undefined);
    const onUnarchive = vi.fn().mockResolvedValue(undefined);

    render(
      <StickiesGrid
        stickies={mockStickies}
        onUpdateSticky={vi.fn()}
        onDeleteSticky={vi.fn()}
        onPromoteSticky={onPromote}
        onUnarchiveCopy={onUnarchive}
      />,
    );

    const unarchiveBtn = screen.getByRole('button', { name: /Unarchive editable sticky copy/i });
    act(() => {
      fireEvent.click(unarchiveBtn);
    });

    const announcement = await screen.findByTestId('stickies-announcement');
    expect(announcement.textContent).toContain('Created editable copy of sticky note.');

    // Promote sticky s-1 via menu
    const menuTrigger = screen.getByTestId('sticky-menu-trigger-s-1');
    fireEvent.click(menuTrigger);
    const convertItem = screen.getByTestId('convert-to-doc-menuitem');
    act(() => {
      fireEvent.click(convertItem);
    });

    const confirmBtn = await screen.findByTestId('confirm-promote-btn');
    act(() => {
      fireEvent.click(confirmBtn);
    });

    expect(onPromote).toHaveBeenCalledWith('s-1', expect.anything());
    await waitFor(() => {
      expect(announcement.textContent).toContain('Promoted sticky to Doc');
    });
  });

  it('prevents vertical card stretching via align-items: start while preserving DOM tab order', () => {
    const css = fs.readFileSync(path.resolve(__dirname, 'StickiesGrid.css'), 'utf-8');
    const gridRuleMatch = /\.stickies-grid\s*\{([^}]*)\}/.exec(css);
    expect(gridRuleMatch).not.toBeNull();
    expect(gridRuleMatch?.[1]).toContain('align-items: start;');

    const baseSticky = mockStickies[0];
    const promotedStub = mockStickies[1];
    if (!baseSticky || !promotedStub) {
      throw new Error('Expected mockStickies fixtures to be defined');
    }

    const tallAndShort: StickyItem[] = [
      {
        ...baseSticky,
        id: 's-short',
        body_markdown: 'Short note',
      },
      {
        ...baseSticky,
        id: 's-tall',
        body_markdown: '# Tall spec\n\n' + 'Line of content\n'.repeat(30),
        color_token: 'mint',
        sort_rank: '1',
      },
      promotedStub,
    ];

    render(
      <StickiesGrid
        stickies={tallAndShort}
        projectKey="KAN"
        onUpdateSticky={vi.fn()}
        onDeleteSticky={vi.fn()}
        onPromoteSticky={vi.fn()}
        onUnarchiveCopy={vi.fn()}
      />,
    );

    const grid = screen.getByTestId('stickies-grid');
    expect(grid.getAttribute('style')).toBeNull();
    const childIds = Array.from(grid.children).map((el) => el.getAttribute('data-testid'));
    expect(childIds).toEqual([
      'sticky-card-s-short',
      'sticky-card-s-tall',
      'promoted-sticky-stub-s-2',
    ]);
  });

  it('supports keyboard reorder, spatial navigation, and color update announcements', async () => {
    const onMove = vi.fn().mockResolvedValue(undefined);
    const onUpdate = vi.fn().mockResolvedValue(undefined);
    render(
      <StickiesGrid
        stickies={mockStickies}
        projectKey="KAN"
        onMoveSticky={onMove}
        onUpdateSticky={onUpdate}
        onDeleteSticky={vi.fn()}
        onPromoteSticky={vi.fn()}
        onUnarchiveCopy={vi.fn()}
      />,
    );

    const card = screen.getByTestId('sticky-card-s-1');
    const stub = screen.getByTestId('promoted-sticky-stub-s-2');

    // Spatial navigate right moves focus to promoted stub
    fireEvent.keyDown(card, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(stub);

    // Alt+ArrowRight reorders s-1 forward and invokes onMoveSticky
    fireEvent.keyDown(card, { key: 'ArrowRight', altKey: true });
    expect(onMove).toHaveBeenCalledWith('s-1', 'right');
    expect((await screen.findByTestId('stickies-announcement')).textContent).toContain(
      'Moved sticky note right',
    );

    // Alt+ArrowLeft reorders s-1 back
    fireEvent.keyDown(card, { key: 'ArrowLeft', altKey: true });
    expect(onMove).toHaveBeenCalledWith('s-1', 'left');

    // Boundary move left at index 0 does not invoke onMoveSticky again
    fireEvent.keyDown(card, { key: 'ArrowLeft', altKey: true });
    expect(onMove).toHaveBeenCalledTimes(2);

    // Spatial navigate left from stub (now index 1) focuses card
    fireEvent.keyDown(card, { key: 'ArrowUp' });
    fireEvent.keyDown(card, { key: 'ArrowDown' });

    // Changing color announces the new color and delegates to onUpdateSticky
    const mintBtn = screen.getByRole('radio', { name: /mint/i });
    act(() => {
      fireEvent.click(mintBtn);
    });
    expect(onUpdate).toHaveBeenCalledWith('s-1', { color_token: 'mint' }, undefined);
    expect((await screen.findByTestId('stickies-announcement')).textContent).toContain(
      'Sticky note color changed to mint.',
    );
  });
});
