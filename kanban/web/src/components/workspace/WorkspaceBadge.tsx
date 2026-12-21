/**
 * WorkspaceBadge Component (KB-P3-AUDIT-07, KAN-13, KAN-566).
 * Backwards-compatible wrapper delegating to shared <EntityAvatar> while preserving
 * existing class names, sizing (16/20/28px), data-testid, and data-tone contracts.
 */

import React, { type JSX } from 'react';
import {
  EntityAvatar,
  deriveEntityLetters,
  deriveEntityTone,
  type EntityAvatarSize,
  type EntityIconType,
} from '../entity/EntityAvatar';
import './WorkspaceBadge.css';

export interface WorkspaceBadgeProps {
  name?: string | null | undefined;
  size?: 'sm' | 'md' | 'lg' | undefined;
  iconType?: EntityIconType | null | undefined;
  iconEmoji?: string | null | undefined;
  iconUrl?: string | null | undefined;
  className?: string | undefined;
  testId?: string | undefined;
}

const WORKSPACE_TO_ENTITY_SIZE: Record<'sm' | 'md' | 'lg', EntityAvatarSize> = {
  sm: 'xs',
  md: 'sm',
  lg: 'lg',
};

export function getWorkspaceInitials(name?: string | null): string {
  return deriveEntityLetters(name);
}

export function getWorkspaceTone(name?: string | null): number {
  return deriveEntityTone(name);
}

export function WorkspaceBadge({
  name,
  size = 'md',
  iconType = 'letters',
  iconEmoji,
  iconUrl,
  className = '',
  testId = 'workspace-badge',
}: WorkspaceBadgeProps): JSX.Element {
  const tone = getWorkspaceTone(name);
  const sizeClass = `workspace-badge--${size}`;
  const isLettersMode = iconType !== 'emoji' && iconType !== 'image';
  const toneClass = isLettersMode ? `workspace-badge--tone-${String(tone)}` : '';
  const fullClassName = ['workspace-badge', sizeClass, toneClass, className]
    .filter(Boolean)
    .join(' ');

  return (
    <EntityAvatar
      name={name ?? ''}
      iconType={iconType}
      iconEmoji={iconEmoji}
      iconUrl={iconUrl}
      size={WORKSPACE_TO_ENTITY_SIZE[size]}
      shape="rounded"
      decorative={true}
      tone={tone}
      className={fullClassName}
      testId={testId}
    />
  );
}
