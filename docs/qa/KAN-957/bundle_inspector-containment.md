# KAN-957 Proof-Bundle Containment Excerpts (Verbatim, Line-Numbered)

Note: negative containment tests live in `agent/tests/qa_validator/test_bundle_inspector.py` (no `agent/tests/test_qa_validator_hardening.py` in this repo) and `kanban/tests/ops/test_qa_packet_verifier.py`.

## 1. Unified `SECRET_PATH_PATTERNS` (`kanban/ops/qa_packet_verifier.py:L117-L126`)
```python
117: SECRET_PATH_PATTERNS: Final[tuple[str, ...]] = (
118:     ".env",
119:     ".env.*",
120:     ".env_*",
121:     ".env-*",
122:     ".envrc",
123:     "*.env",
124:     ".direnv",
125:     ".direnv/*",
126:     "*/.direnv/*",
```
## 2. Shared Import Edge (`agent/qa_validator/bundle_inspector.py:L34-L44`)
```python
 34: from kanban.ops.qa_packet_verifier import (
 35:     PNG_HEADER,
 36:     SECRET_PATH_PATTERNS,
 37:     QAPacketContainmentError,
 40:     check_no_symlink_segments,
 42:     collect_packet_files,
 43:     inspect_png_bytes,
 44:     is_secret_repo_path,
```
## 3. Parent-Segment Symlink Walk & `O_NOFOLLOW` + `fstat` (`S_ISREG`)
`kanban/ops/qa_packet_verifier.py:L599-L605`:
```python
599:     if not stat.S_ISREG(lstat_res.st_mode):
600:         msg = f"Path is not a regular file: {file_path}"
601:         raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)
603:     open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
605:         return os.open(file_path, open_flags)
```
`agent/qa_validator/bundle_inspector.py:L565-L591`:
```python
565: def check_no_parent_symlink_segments(path: Path, *, label: str) -> None:
568:         if path.is_absolute():
569:             check_no_symlink_segments(path, base_dir=Path(path.anchor), label=label)
570:             return
572:         check_no_symlink_segments(cwd, base_dir=Path(cwd.anchor), label=label)
573:         check_no_symlink_segments(cwd / path, base_dir=cwd, label=label)
586:     fd = _open_regular_file_nofollow(entry_path)
588:         st = os.fstat(fd)
589:         if not stat.S_ISREG(st.st_mode):
591:             raise ProofInspectionError(_CODE_INVALID_ENTRY, msg)
```
## 4. Secret-Filename Rejection (`agent/qa_validator/bundle_inspector.py:L204-L208,L649-L652`)
```python
204:     check_no_parent_symlink_segments(ticket_path, label="ticket_file")
206:     if is_secret_repo_path(ticket_path.name) or is_secret_repo_path(rel_check):
208:         raise ProofInspectionError(_CODE_SECRET_PATH_DENIED, msg)
649:     for rel_path, entry in collected_files.items():
650:         if is_secret_repo_path(rel_path):
652:             raise ProofInspectionError(_CODE_SECRET_PATH_DENIED, msg)
```
## 5. Negative Unit Tests Driving Each Branch
- `agent/tests/qa_validator/test_bundle_inspector.py:L470-L474` (`SECRET_PATH_PATTERNS is qpv.SECRET_PATH_PATTERNS`), `L493-L500` (parent symlink `PROOF_SYMLINK_ESCAPE`), `L521-L525` (secret filenames `PROOF_SECRET_PATH_DENIED`), `L552-L560` (`os.fstat` `S_IFIFO` -> `PROOF_INVALID_ENTRY`).
- `kanban/tests/ops/test_qa_packet_verifier.py:L75-L78` (`.envrc`/`.env_*`/`.env-*`/`.direnv/*`), `L99-L103` (secret rejection without `repo_root`), `L129-L146` (`O_NOFOLLOW` + `fstat` symlink `CODE_SYMLINK_ESCAPE` & FIFO `CODE_INVALID_ENTRY`).
