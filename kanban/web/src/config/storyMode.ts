// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Checks whether internal /__dev/* development story pages are enabled.
 * Strictly gated to development mode or explicit VITE_ENABLE_STORY=1 test builds.
 */
export function isStoryEnabled(devMode: boolean, storyEnv?: string): boolean {
  if (devMode) {
    return true;
  }
  return storyEnv === '1';
}
