# UI Specialist Review: KAN-594

- **Ticket**: `KAN-594` (`[KB-USER-AVATAR-FALLBACK-AND-RESIZE-GUARD] Stop Offering Resize/Zoom on Broken Pictures & Render 1-2 Letter User Monograms on Login & Across UI`)
- **Reviewed Commits**: Merged commit `df2eea2f` (feature commit `78432755`)
- **Verdict**: **APPROVED**

---

## 1. Component Architecture, Security & Design Token Audit

### 1.1 `UserAvatar` Primitive
- **Files**: `kanban/web/src/components/user/UserAvatar.tsx`, `UserAvatar.css`, `UserAvatar.test.tsx`
- **Allowlisted Avatar URL Validation (`isSafeUserAvatarUrl`, `UserAvatar.tsx#L45-L56`)**: Strictly permits non-empty same-origin `/` paths (rejecting `//` and `/\`) and non-empty `blob:` URLs while rejecting `http:`, `https:`, `data:`, `javascript:`, `vbscript:`, leading/trailing whitespace, and ASCII control characters (`\u0000-\u001F`, `\u007F`). Verified in `UserAvatar.test.tsx#L11-L35`.
- **Monogram Derivation (`deriveUserMonogram`, `UserAvatar.tsx#L62-L138`)**:
  - Returns `'?'` when `redacted === true` (`#L98-L100`).
  - Follows priority order `displayName` -> `handle` (leading `@` stripped) -> `username` (leading `@` stripped) -> `email` local-part -> `'U'`.
  - Skips UUID-like identifiers via `isUuidLike` (`#L37-L38`, `#L58-L60`, `#L128-L130`).
  - Extracts 1-2 uppercase letters across multi-token delimiters (`[\s._-]+`) and single-token CamelCase (`/[a-z]([A-Z])/`), falling back to a single uppercase initial or `'U'`.
- **Flicker-Free Loading & Fail-Closed Unmount (`UserAvatar.tsx#L188-L280`, `UserAvatar.css#L101-L125`)**:
  - Always renders `.user-avatar__fallback` underneath so monograms display immediately without layout shift.
  - Renders `<img>` only when `safeUrl && failedUrl !== safeUrl` (`#L267`), starting with `.user-avatar__img--loading` (`opacity: 0; pointer-events: none`) until `onLoad` confirms `img.naturalWidth > 0 && img.naturalHeight > 0` (`#L238-L240`), then applying `.user-avatar__img--ready` (`opacity: 1`).
  - On `onError` or `0x0` natural dimensions (`#L241-L254`), clears `loadedUrl`, records `failedUrl` to cleanly unmount `<img>`, and notifies `onValidImageChange(false)` and `onImageError(url)`.
- **Tokens, Inline Styles & CSP**: Zero inline `style={{...}}` props in `UserAvatar.tsx`. `UserAvatar.css` uses canonical CSS tokens (`--radius-full`, `--font-sans`, `--sticky-amber`, `--sticky-mint`, `--sticky-sky`, `--sticky-lavender`, `--sticky-coral`, `--sticky-slate`, `--fg-primary`, `--border-subtle`, `--bg-hover`, `--fg-muted`) across all 6 sizes (`xs` through `2xl`) and 6 deterministic tone classes (`deriveUserTone`, `#L143-L167`), with zero hardcoded hex colors.

### 1.2 Personal Settings, Lightbox & Crop Guardrails
- **`PersonalSettingsPage.tsx` (`#L188-L209`, `#L779-L845`, `#L1745-L1751`)**:
  - Computes `hasValidAvatar = Boolean(currentAvatarUrl && validAvatarUrl === currentAvatarUrl)` driven by `handleAvatarValidChange`.
  - When `hasValidAvatar` is false (missing, invalid, loading, or 404/broken avatar), omits `<button aria-label="Zoom profile picture">`, the zoom hover overlay, the `Remove` button (`data-testid="remove-avatar-btn"`), and `<AvatarLightboxModal>`, rendering only the non-interactive `<div className="kb-personal-settings-avatar-preview">` monogram and `Upload Picture`.
  - Automatically closes the lightbox (`setIsLightboxOpen(false)`) if `handleAvatarValidChange(false)` fires (`#L204-L206`).
- **`AvatarLightboxModal.tsx` (`#L38-L76`, `#L326-L382`)**:
  - Re-validates `isSafeUserAvatarUrl(avatarUrl)` on mount/update and invokes `onClose()` immediately if unsafe (`#L41-L44`).
  - Checks `img.naturalWidth <= 0 || img.naturalHeight <= 0` in `img.onload` and invokes `onClose()` (`#L52-L57`); invokes `onClose()` on `img.onerror` (`#L64-L69`).
  - Disables zoom-out (`-`), zoom slider, zoom-in (`+`), and `Reset` controls until `imageLoaded` is true (`#L333`, `#L346`, `#L362`, `#L378`).
- **`AvatarCropModal.tsx` (`#L44-L79`, `#L265-L315`, `#L377-L447`)**:
  - Zero raw-file `onSave(file)` bypasses remain: `handleSave` exits early if `!imageLoaded || imageError || isSaving || isExporting || !imageRef.current` (`#L266-L268`), and surfaces `avatar-crop-error` instead of passing raw `file` if `getContext('2d')` is unavailable, `toBlob` is missing, or `toBlob` returns `null` (`#L274-L314`).
  - Rejects `0x0` images (`#L53-L58`), disables zoom controls and `Save Picture` when `!imageLoaded || imageError || isSaving || isExporting` (`#L390`, `#L403`, `#L419`, `#L443`).
- **`PersonalSettingsPage.css` (`#L140-L154`, `#L196-L200`, `#L704-L710`, `#L982-L986`)**:
  - Enforces 44px touch targets (`min-width: var(--tap-min); min-height: var(--tap-min)`) on `.kb-avatar-lightbox-close-btn`, `.kb-avatar-lightbox-zoom-btn`, `.kb-avatar-crop-close-btn`, and `.kb-avatar-crop-zoom-btn` under `@media (max-width: 767px), (pointer: coarse)`. Zero inline `style={{...}}` across `PersonalSettingsPage.tsx`, `AvatarLightboxModal.tsx`, `AvatarCropModal.tsx`, and `Topbar.tsx`.

### 1.3 Integrated UI Surfaces Spot-Check
- Verified `<UserAvatar>` integration across `Topbar.tsx` (`lg` & `xl`), `PersonalSettingsPage.tsx` (`2xl`), `AccessInspectorPopover.tsx` (`sm`), `ManageAccessModal.tsx` (`sm`), `ActivityEventRow.tsx` (`sm`), `CommentCard.tsx` (`md`), `AuthStudioPage.tsx` (`md`), `BoardCard.tsx` (`xs`), `AssigneesRow.tsx` (`xs` & `sm`), `CreatedByRow.tsx` (`sm`), `WorkspaceSettingsPage.tsx` (`md`), `ProjectSettingsPage.tsx` (`sm` & `md`), and `TableView.tsx` (`xs`).

---

## 2. Playwright Visual QA Across Viewports & Themes

All 5 screenshots in `docs/qa/KAN-594/screenshots/` were inspected directly via `read_file`:
1. **`docs/qa/KAN-594/screenshots/desktop-light-monogram-2letter-AO.png`** (`1440x900` Light): Crisp 2-letter `AO` monogram for `Adam Outler` in `2xl` Personal Settings preview, topbar `lg` button, and open user menu `xl` card; only `Upload Picture` shown (zoom button, hover overlay, and `Remove` button absent).
2. **`docs/qa/KAN-594/screenshots/desktop-dark-monogram-1letter-A-broken404.png`** (`1440x900` Dark): Broken 404 avatar fails closed to crisp 1-letter `A` monogram for `admin` in both `2xl` preview and topbar `lg` badge with zero broken-image icon and zero zoom/`Remove` controls.
3. **`docs/qa/KAN-594/screenshots/mobile-monogram-settings-390x844.png`** (`390x844` Mobile Light): Responsive mobile topbar and single-column settings card with zero horizontal overflow or clipping.
4. **`docs/qa/KAN-594/screenshots/desktop-light-valid-avatar-zoom-lightbox.png`** (`1440x900` Light): Valid PNG unlocks zoom and opens `AvatarLightboxModal` with loaded raster picture centered in canvas and active zoom slider/buttons.
5. **`docs/qa/KAN-594/screenshots/board-and-drawer-monograms.png`** (`1440x900` Light): Board view and `KAN-1` issue drawer render `AO` monograms cleanly alongside autonomous agent `WORKPAD` robot badge.

---

## 3. Final Verdict

**APPROVED** - All UI design system, accessibility, security fail-closed invariants, visual layout checks across Desktop Light/Dark and Mobile viewports, and unit/build gates pass for **KAN-594** (`df2eea2f`).
