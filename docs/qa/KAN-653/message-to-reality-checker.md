## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/attachments/raster.py` | `L9-L523` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_009.py` | `L1-L298` | Test |

---

# Forensic Verification Packet - KAN-653 (SEC-CNTWEB-009)

- **Ticket:** `KAN-653` (`SEC-CNTWEB-009` / `CWE-400`)
- **Title:** Raster Sanitizer Unchecked Format Parity, Uncaught Lazy-Decode Crashes, and Thread-Unsafe Warnings Filter Race
- **Branch:** `fix/KAN-653-raster-format-warnings` (branched cleanly from `22393015`)

## Implemented Defenses
1. **Thread-Safe Module-Level `DecompressionBombWarning` Enforcement (`kanban/attachments/raster.py`):**
   - Configured `warnings.simplefilter("error", Image.DecompressionBombWarning)` once at module import time right alongside `Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS`.
   - Removed all thread-unsafe `warnings.catch_warnings()` blocks from `sanitize_and_reencode_raster_sync` and `_open_verified_static_image` so concurrent uploads behind `_RASTER_SEMAPHORE = asyncio.Semaphore(4)` never race on process-global `warnings.filters`.
2. **Decoder Restriction & Explicit `im.format` Parity (`kanban/attachments/raster.py`):**
   - Added `_open_image_verified(raw_bytes, pil_format)` calling `Image.open(bio, formats=[pil_format])` and verifying `(im.format or "").upper() == pil_format.upper()` across attachment raster, avatar, and entity-icon pipelines (`415 MIME_MISMATCH_OR_UNSUPPORTED` on any mismatch).
3. **Full Pipeline Lazy-Decode Error Guard (`kanban/attachments/raster.py`):**
   - Added `@contextmanager def _pillow_error_guard()` wrapping image open, dimension validation, `load()`, `ImageSequence.Iterator()`, `paste()`, frame/loop metadata integer conversion, thumbnail downscaling, and `save()` across both `sanitize_and_reencode_raster_sync` and `_sanitize_single_frame_raster_sync` / `_open_verified_static_image`.
   - Maps `DecompressionBombError` / `DecompressionBombWarning` deterministically to HTTP `422 IMAGE_DIMENSIONS_EXCEEDED` and corrupt/truncated/malformed decode failures (`OSError`, `SyntaxError`, `ValueError`, `TypeError`, `EOFError`, `LookupError`, `ArithmeticError`) to HTTP `415 MIME_MISMATCH_OR_UNSUPPORTED` with zero unhandled `500` errors.

## Verification Summary
- **Pytest + Branch Coverage (`pytest -q -W error`, 0 warnings):**
  - `306 passed in 100.51s` across `kanban/tests/api/test_sec_cntweb_009.py`, `kanban/tests/attachments/`, and `kanban/tests/content/`.
  - Statement+branch coverage: `kanban/attachments/raster.py` 95%, `kanban/tests/api/test_sec_cntweb_009.py` 100%, total 97%.
- **Static Gates (all exited 0):**
  - `uv run ruff check .`
  - `uv run ruff format --check .` (3792 files)
  - `uv run mypy` (1583 files)
  - `uv run lint-imports` (2 kept, 0 broken)
  - `uv run python3 -m scripts.check_no_dashes --all`
