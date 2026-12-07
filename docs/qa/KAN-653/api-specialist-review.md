# API Specialist Review - KAN-653 (SEC-CNTWEB-009)

N/A - Non-UI / Non-API Internal Ticket.

KAN-653 hardens `kanban/attachments/raster.py`:
- Configures `warnings.simplefilter("error", Image.DecompressionBombWarning)` once at module import time instead of mutating global `warnings.filters` concurrently across worker threads via `warnings.catch_warnings()`.
- Enforces `Image.open(bio, formats=[pil_format])` plus `im.format == pil_format` parity in `_open_image_verified`.
- Wraps open, dimension check, lazy pixel decode (`load`, `paste`, `ImageSequence.Iterator`), metadata parsing, and `save()` in `_pillow_error_guard()`, mapping decompression bombs to `422 IMAGE_DIMENSIONS_EXCEEDED` and corrupt/truncated payloads to `415 MIME_MISMATCH_OR_UNSUPPORTED` (zero unhandled `500` errors).
