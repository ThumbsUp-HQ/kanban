// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import type React from 'react';

/**
 * Handles WAI-ARIA Authoring Practices roving tabindex keyboard navigation
 * (ArrowLeft, ArrowRight, Home, End) across [role="tab"] items in a tablist.
 */
export function handleRovingTablistKeyDown(e: React.KeyboardEvent<HTMLElement>): void {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
    return;
  }
  const tabs = Array.from(
    e.currentTarget.querySelectorAll<HTMLElement>(
      '[role="tab"]:not([disabled]):not([aria-disabled="true"])',
    ),
  );
  if (tabs.length === 0) {
    return;
  }
  const currentIndex = tabs.indexOf(document.activeElement as HTMLElement);
  let targetIndex = 0;
  if (e.key === 'ArrowRight') {
    targetIndex = currentIndex >= 0 ? (currentIndex + 1) % tabs.length : 0;
  } else if (e.key === 'ArrowLeft') {
    targetIndex =
      currentIndex >= 0 ? (currentIndex - 1 + tabs.length) % tabs.length : tabs.length - 1;
  } else if (e.key === 'Home') {
    targetIndex = 0;
  } else if (e.key === 'End') {
    targetIndex = tabs.length - 1;
  }
  const target = tabs[targetIndex];
  if (!target) {
    return;
  }
  e.preventDefault();
  target.focus();
  if (target.tagName === 'BUTTON') {
    target.click();
  }
}
