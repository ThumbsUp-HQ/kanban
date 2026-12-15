# UI & UX Specialist Review - KAN-842

**Status: APPROVED**
**Reviewer:** `ux-architect-842` (Read-Only UX/IA Specialist Audit, Board #38)
**Target Files:** `kanban/web/src/features/auth/SetupClaimPage.tsx`, `README.md`, `deploy/dockerhub/README.md`, `deploy/standalone/compose.yaml`, `docs/qa/KAN-842/screenshots/`

---

### Audit Findings

1. **`SetupClaimPage.tsx` Client/Server UX Parity & Security Hygiene (`PASS`)**
   - **Step 1 Fields (`L449-L653`):** Clean single-column form with accessible labels (`htmlFor`/`id`), `aria-describedby` helper associations (`setup-password-helper`, `setup-project-key-helper`), `FieldHelpHint` popovers on `Master Password` (`L507-L515`) and `Initial Project Key` (`L612-L621`), and dynamic email placeholder (`${username.trim() || 'admin'}@local.kanban`, `L497`).
   - **Username `3-63` Validation (`L25`, `L180-L186`):** `USERNAME_REGEX = /^[a-z0-9][a-z0-9._-]{2,62}$/` enforces 3-63 chars starting with `[a-z0-9]`, paired with clear inline alert copy (`'Username must be 3-63 characters (lowercase letters, digits, ., _, -).'`, `L182`) and `alertRef.current.focus()` (`L170-L173`).
   - **Workspace Slug Stripping (`L26`, `L99-L108`, `L580-L583`):** Direct slug input (`L582`) lowercases and strips `[^a-z0-9-]` (`my_team` -> `myteam`), aligning with `WORKSPACE_SLUG_REGEX = /^[a-z0-9][a-z0-9-]{1,62}$/` (`L26`) and error copy (`L215`).
   - **Plain HTTP TOTP Auto-Selection (`L72-L83`, `L158-L167`, `L692-L696`):** `isPlainHttp` (`L73-L77`) defaults `enrollMethod` to `'totp'` (`L81-L83`) on non-localhost/non-`127.0.0.1` HTTP origins, auto-starts TOTP enrollment (`L158-L167`), and surfaces explicit WebAuthn HTTPS guidance (`L693-L695`) when switching back to the Passkey tab. (`README.md:200` and `deploy/dockerhub/README.md:207` accurately clarify that `127.0.0.1` users should also select TOTP due to W3C WebAuthn raw-IP `rp.id` rules while noting auto-selection applies to plain non-localhost HTTP.)
   - **URL History Token Stripping (`L47-L56`, `L111-L119`, `L249`):** Captures `?token=` into `tokenRef` before mount `useEffect` immediately runs `window.history.replaceState(null, '', '/setup')` (`L116`), then nulls `tokenRef.current` after claim (`L249`).

2. **3-Track First-Run Onboarding Hierarchy (`README.md:63-218` & `deploy/standalone/compose.yaml`) (`PASS`)**
   - **Shared Contract (`L65`):** Clearly states all 3 tracks converge on container `thumbs-up-kanban`, port `8080`, `kanban_data:/var/lib/kanban/data`, `/run/kanban` tmpfs, and the shared first-boot claim flow.
   - **Track Hierarchy:** Option 1 Docker Hub Compose comes first (`L67-L132`) with inline `compose.yaml` matching `deploy/standalone/compose.yaml` (`L1-L29`) verbatim, explicit warning against running bare `docker compose up -d` on the 9-service/5-network root `docker-compose.yml` (`L111`), Option 2 direct GitHub `.git#main` build (`L134-L155`), and Option 3 local source build with `KB_GIT_COMMIT`/`KB_GIT_COMMIT_COUNT`/`KB_BUILD_TIMESTAMP` provenance (`L157-L183`).
   - **First-Boot Claim Flow (`L185-L207`):** Explains `[REDACTED:SETUP_TOKEN]` log redaction, uses newline-safe `printf 'http://localhost:8080/setup?token=%s\n' "$(docker exec thumbs-up-kanban cat /run/kanban/setup_token)"` (`L195`), warns against bare `/setup`, and provides clear origin/MFA guidance (`localhost`, `127.0.0.1`/LAN IP, HTTPS reverse proxy).

3. **Docker Hub README Hygiene (`deploy/dockerhub/README.md`) (`PASS`)**
   - Option 1 Docker Compose comes first (`L60-L105`) with root `docker-compose.yml` warning (`L100`), followed by Option 1B/2/3 (`L110-L176`), First-Boot Admin Claim with newline-safe `printf` (`L192-L212`), and Canonical Environment Variables (`L245-L257`) showing `KB_TRUSTED_PROXIES` default `""` (empty / disabled).
   - Programmatic checks passed: `18,425` bytes (`<= 24,000`), `0` `curl` occurrences, `0` relative or `#anchor` links, and `0` em/en-dashes (`\u2014`/`\u2013`) in both `deploy/dockerhub/README.md` and `README.md:63-218`.

4. **Playwright Visual & Responsive Inspection (`docs/qa/KAN-842/screenshots/`) (`PASS`)**
   - `desktop-setup-claim-1440x900.png` & `desktop-setup-claim-dark-1440x900.png`: Crisp light and dark surface/text/placeholder contrast, clean spacing, inline `?` help hints, visible focus ring on `Workspace Slug` showing `myteam`, high-contrast primary CTA, zero overlap/clipping.
   - `tablet-setup-claim-1024x768.png` & `mobile-setup-claim-390x844.png`: Centered responsive panel with generous margins at 1024px and full-width padded card at 390px, clean helper text wrapping, `myteam` slug value clearly visible, zero horizontal overflow or clipping.

Status: APPROVED
