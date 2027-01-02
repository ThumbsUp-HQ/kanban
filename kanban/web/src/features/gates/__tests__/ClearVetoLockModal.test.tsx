// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../../../api/client';
import { ClearVetoLockModal, MAX_VETO_RESET_NOTE_LENGTH } from '../ClearVetoLockModal';

describe('ClearVetoLockModal (KAN-984)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders nothing when isOpen is false', () => {
    const { container } = render(
      <ClearVetoLockModal isOpen={false} issueKey="KAN-10" onClose={vi.fn()} />,
    );
    expect(container.firstChild).toBeNull();
  });

  it('submits single reset with trimmed note, stops propagation, and focuses confirm button', async () => {
    const postSpy = vi.spyOn(client.apiClient, 'post').mockResolvedValue({ status: 'reset' });
    const onCleared = vi.fn();
    const onClose = vi.fn();
    const outerClick = vi.fn();

    render(
      <div onClick={outerClick}>
        <ClearVetoLockModal
          isOpen={true}
          issueKey="KAN-984"
          onCleared={onCleared}
          onClose={onClose}
        />
      </div>,
    );

    const modal = screen.getByTestId('clear-veto-lock-modal');
    expect(modal.textContent).toContain('Clear Veto Lock on KAN-984');

    // Focus lands on Confirm button after setTimeout(0)
    await waitFor(() => {
      expect(document.activeElement).toBe(screen.getByTestId('clear-veto-lock-confirm-btn'));
    });

    // Click and non-Escape keyDown inside modal must not bubble
    fireEvent.click(modal);
    fireEvent.pointerDown(modal);
    fireEvent.keyDown(modal, { key: 'a' });
    expect(outerClick).not.toHaveBeenCalled();

    // Note is capped at MAX_VETO_RESET_NOTE_LENGTH
    const noteInput = screen.getByTestId('clear-veto-lock-note-input');
    fireEvent.change(noteInput, { target: { value: 'x'.repeat(MAX_VETO_RESET_NOTE_LENGTH + 50) } });
    expect(screen.getByTestId('clear-veto-lock-char-count').textContent).toBe(
      `${String(MAX_VETO_RESET_NOTE_LENGTH)}/${String(MAX_VETO_RESET_NOTE_LENGTH)}`,
    );

    fireEvent.change(noteInput, { target: { value: '  Verified fix  ' } });
    fireEvent.keyDown(noteInput, { key: 'Enter', ctrlKey: true });

    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledWith('/api/v1/issues/{issue_key}/reset-rework-breaker', {
        params: { issue_key: 'KAN-984' },
        body: { note: 'Verified fix' },
      });
      expect(onCleared).toHaveBeenCalledWith(['KAN-984']);
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it('closes on Escape, backdrop click, close button, and cancel button', () => {
    const onClose = vi.fn();
    render(<ClearVetoLockModal isOpen={true} issueKey="KAN-11" onClose={onClose} />);

    fireEvent.click(screen.getByTestId('clear-veto-lock-close-btn'));
    fireEvent.click(screen.getByTestId('clear-veto-lock-cancel-btn'));
    fireEvent.click(screen.getByTestId('clear-veto-lock-backdrop'));
    fireEvent.keyDown(screen.getByTestId('clear-veto-lock-backdrop'), { key: 'Escape' });
    fireEvent.keyDown(document, { key: 'Escape' });

    expect(onClose).toHaveBeenCalledTimes(5);
  });

  it('extracts API error messages from detail, message, title, Error, and unknown fallback', async () => {
    const errors: unknown[] = [
      { detail: 'Server detail error' },
      { message: 'Server message error' },
      { title: 'Server title error' },
      new Error('Native Error text'),
      new Error('   '),
      'non-object-failure',
    ];
    const expected = [
      'Server detail error',
      'Server message error',
      'Server title error',
      'Native Error text',
      'Failed to clear veto lock. Please try again.',
      'Failed to clear veto lock. Please try again.',
    ];

    const postSpy = vi.spyOn(client.apiClient, 'post');
    render(<ClearVetoLockModal isOpen={true} issueKey="KAN-12" onClose={vi.fn()} />);

    for (let i = 0; i < errors.length; i += 1) {
      postSpy.mockRejectedValueOnce(errors[i]);
      fireEvent.click(screen.getByTestId('clear-veto-lock-confirm-btn'));
      await waitFor(() => {
        expect(screen.getByTestId('clear-veto-lock-error').textContent).toBe(expected[i]);
      });
    }
  });

  it('supports project bulk mode (singular, plural, zero disabled) and calls onBulkCleared + onCleared', async () => {
    const apiFetchSpy = vi.spyOn(client, 'apiFetch').mockResolvedValue({
      status: 'reset',
      project_key: 'KAN',
      unlocked_count: 2,
      unlocked_keys: ['KAN-1', 'KAN-2'],
      skipped_pending_keys: ['KAN-3'],
    });
    const onBulkCleared = vi.fn();
    const onCleared = vi.fn();
    const onClose = vi.fn();

    const { rerender } = render(
      <ClearVetoLockModal
        isOpen={true}
        mode="bulk"
        projectKey="KAN"
        lockedCount={0}
        onClose={onClose}
      />,
    );
    expect(screen.getByTestId<HTMLButtonElement>('clear-veto-lock-confirm-btn').disabled).toBe(
      true,
    );

    rerender(
      <ClearVetoLockModal
        isOpen={true}
        mode="bulk"
        projectKey="KAN"
        lockedCount={1}
        onClose={onClose}
      />,
    );
    expect(screen.getByTestId('clear-veto-lock-modal').textContent).toContain(
      'Unlock 1 locked ticket in KAN?',
    );

    rerender(
      <ClearVetoLockModal
        isOpen={true}
        mode="bulk"
        projectKey="KAN"
        lockedCount={2}
        onBulkCleared={onBulkCleared}
        onCleared={onCleared}
        onClose={onClose}
      />,
    );
    expect(screen.getByTestId('clear-veto-lock-modal').textContent).toContain(
      'Unlock 2 locked tickets in KAN?',
    );

    fireEvent.click(screen.getByTestId('clear-veto-lock-confirm-btn'));

    await waitFor(() => {
      expect(apiFetchSpy).toHaveBeenCalledWith(
        'POST',
        '/api/v1/projects/{project_ref}/reset-rework-breakers',
        { params: { project_ref: 'KAN' }, body: { note: null } },
      );
      expect(onBulkCleared).toHaveBeenCalledWith(
        expect.objectContaining({ unlocked_keys: ['KAN-1', 'KAN-2'] }),
      );
      expect(onCleared).toHaveBeenCalledWith(['KAN-1', 'KAN-2']);
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it('supports bulk issueKeys fallback, single-title fallback without key, and custom onConfirm', async () => {
    const postSpy = vi.spyOn(client.apiClient, 'post').mockResolvedValue({ status: 'reset' });
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    const onCleared = vi.fn();
    const onClose = vi.fn();

    const { rerender } = render(
      <ClearVetoLockModal isOpen={true} onClose={onClose} />,
    );
    expect(screen.getByTestId('clear-veto-lock-modal').textContent).toContain('Clear Veto Lock');
    expect(screen.getByTestId<HTMLButtonElement>('clear-veto-lock-confirm-btn').disabled).toBe(
      true,
    );
    const form = screen.getByTestId('clear-veto-lock-modal').querySelector('form');
    if (form) fireEvent.submit(form);
    expect(postSpy).not.toHaveBeenCalled();

    rerender(
      <ClearVetoLockModal
        isOpen={true}
        mode="bulk"
        issueKeys={['KAN-1', 'KAN-2', ' ']}
        onCleared={onCleared}
        onClose={onClose}
      />,
    );
    expect(screen.getByTestId('clear-veto-lock-modal').textContent).toContain(
      'Clear Veto Lock (2 tickets)',
    );
    fireEvent.click(screen.getByTestId('clear-veto-lock-confirm-btn'));
    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledTimes(2);
      expect(onCleared).toHaveBeenCalledWith(['KAN-1', 'KAN-2']);
    });

    rerender(
      <ClearVetoLockModal
        isOpen={true}
        issueKey="KAN-99"
        onConfirm={onConfirm}
        onCleared={onCleared}
        onClose={onClose}
      />,
    );
    fireEvent.click(screen.getByTestId('clear-veto-lock-confirm-btn'));
    await waitFor(() => {
      expect(onConfirm).toHaveBeenCalledWith(null, ['KAN-99']);
    });
  });
});
