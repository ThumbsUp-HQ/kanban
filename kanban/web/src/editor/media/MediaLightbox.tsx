/**
 * Full-Viewport Lightbox Modal for Vector and Raster Media (KB-P3-48, S5.4).
 * Accessible dialog with focus trap, Escape dismissal, backdrop persistence,
 * and 10% - 800% cursor-centered pan/zoom.
 */

import React, {
  useEffect,
  useRef,
  type JSX,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { MediaViewport, type MediaBackdropKind } from './MediaViewport';
import { useFocusTrap } from '../../features/drawer/useFocusTrap';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../../hooks/useBackdropDismiss';
import './MediaViewport.css';

export interface MediaLightboxProps {
  isOpen: boolean;
  onClose: () => void;
  src: string;
  alt?: string | undefined;
  rawSource?: string | undefined;
  backdrop: MediaBackdropKind;
  onBackdropChange: (next: MediaBackdropKind) => void;
  safeFilename?: string | undefined;
  triggerRef?: React.RefObject<HTMLElement | null> | undefined;
  children?: ReactNode | undefined;
}

export function MediaLightbox({
  isOpen,
  onClose,
  src,
  alt = '',
  rawSource,
  backdrop,
  onBackdropChange,
  safeFilename,
  triggerRef,
}: MediaLightboxProps): JSX.Element | null {
  const lightboxRef = useRef<HTMLDivElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);

  useFocusTrap(isOpen, lightboxRef, {
    autoFocus: true,
    initialFocusRef: closeButtonRef,
    restoreFocus: false,
    onEscape: onClose,
  });

  useEffect(() => {
    if (!isOpen) {
      return;
    }
    const triggerEl = triggerRef?.current ?? null;
    const fallbackOpener = document.activeElement as HTMLElement | null;
    return () => {
      const target = triggerEl ?? fallbackOpener;
      if (target && target.isConnected && typeof target.focus === 'function') {
        target.focus();
      }
    };
  }, [isOpen, triggerRef]);

  const backdropDismissProps = useBackdropDismiss(onClose, {
    enabled: isOpen,
    backdropRef: lightboxRef,
    shouldDismiss: () => !isTopLevelOverlayOpen(),
  });

  if (!isOpen) {
    return null;
  }

  const lightboxContent = (
    <div
      {...backdropDismissProps}
      ref={(el) => {
        lightboxRef.current = el;
        backdropDismissProps.ref(el);
      }}
      className="media-lightbox-overlay"
      role="dialog"
      aria-modal="true"
      aria-label="Media Lightbox"
    >
      <div className="media-lightbox-content">
        <button
          ref={closeButtonRef}
          type="button"
          className="media-lightbox-close"
          aria-label="Close lightbox (Escape)"
          onClick={onClose}
        >
          ✕
        </button>

        <MediaViewport
          src={src}
          alt={alt}
          rawSource={rawSource}
          isLightbox
          initialBackdrop={backdrop}
          onBackdropChange={onBackdropChange}
          safeFilename={safeFilename}
        />
      </div>
    </div>
  );

  return createPortal(lightboxContent, document.body);
}
