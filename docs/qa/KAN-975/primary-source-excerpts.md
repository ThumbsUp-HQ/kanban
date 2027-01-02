# KAN-975 Primary Source Excerpts

Generated programmatically from disk (`read_text().splitlines()`, 1-indexed, base `2f4733a04`).

## 1. `scripts/ci/bin/ssh-keygen` (atomic creation, `-Y` gate, wire bounds, `allowed_signers` fail-closed) (`L56-L66, L76-L80, L115-L131, L156-L168, L182-L209, L260-L284, L362-L374, L397-L413, L647-L662` of `666`)
```python
  56: def _read_ssh_str(buf: bytes, offset: int) -> tuple[bytes, int]:
  57:     if offset < 0 or offset + 4 > len(buf):
  58:         msg = "Truncated SSH string length"
  59:         raise ValueError(msg)
  60:     (length,) = struct.unpack(">I", buf[offset : offset + 4])
  61:     start = offset + 4
  62:     end = start + length
  63:     if end > len(buf):
  64:         msg = "Truncated SSH string payload"
  65:         raise ValueError(msg)
  66:     return buf[start:end], end
# ...
  76: def _validate_wire_pubkey(wire_pk: bytes) -> bytes:
  77:     if not wire_pk.startswith(SSH_ED25519_HEADER) or len(wire_pk) != SSH_ED25519_WIRE_LEN:
  78:         msg = "Invalid ssh-ed25519 wire public key"
  79:         raise ValueError(msg)
  80:     return wire_pk[len(SSH_ED25519_HEADER) :]
# ...
 115: def _write_file_exclusive(path: Path, data: bytes, mode: int) -> None:
 116:     flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW
 117:     fd = os.open(path, flags, mode)
 118:     try:
 119:         os.fchmod(fd, mode)
 120:         view = memoryview(data)
 121:         written = 0
 122:         while written < len(view):
 123:             written += os.write(fd, view[written:])
 124:     except BaseException:
 125:         os.close(fd)
 126:         with contextlib.suppress(OSError):
 127:             path.unlink(missing_ok=True)
 128:         raise
 129:     os.close(fd)
 130: 
 131: 
# ...
 156: def _parse_sig_inner(sig_inner: bytes) -> bytes:
 157:     sig_type, inner_off = _read_ssh_str(sig_inner, 0)
 158:     raw_sig, inner_end = _read_ssh_str(sig_inner, inner_off)
 159:     if inner_end != len(sig_inner):
 160:         msg = "Unexpected trailing bytes in SSHSIG signature payload"
 161:         raise ValueError(msg)
 162:     if sig_type != b"ssh-ed25519":
 163:         msg = f"Unsupported SSHSIG signature type: {sig_type!r}"
 164:         raise ValueError(msg)
 165:     if len(raw_sig) != ED25519_RAW_SIG_LEN:
 166:         msg = f"Invalid Ed25519 signature length: {len(raw_sig)}"
 167:         raise ValueError(msg)
 168:     return raw_sig
# ...
 182:         raise ValueError(msg) from exc
 183:     if len(blob) < 10 or not blob.startswith(SSHSIG_MAGIC):  # noqa: PLR2004
 184:         msg = "Invalid SSHSIG magic"
 185:         raise ValueError(msg)
 186:     offset = 6
 187:     (version,) = struct.unpack(">I", blob[offset : offset + 4])
 188:     if version != 1:
 189:         msg = f"Unsupported SSHSIG version: {version}"
 190:         raise ValueError(msg)
 191:     offset += 4
 192:     wire_pk, offset = _read_ssh_str(blob, offset)
 193:     ns_bytes, offset = _read_ssh_str(blob, offset)
 194:     _reserved, offset = _read_ssh_str(blob, offset)
 195:     hash_alg, offset = _read_ssh_str(blob, offset)
 196:     sig_inner, offset = _read_ssh_str(blob, offset)
 197:     if offset != len(blob):
 198:         msg = "Unexpected trailing bytes in SSHSIG blob"
 199:         raise ValueError(msg)
 200:     if hash_alg != b"sha512":
 201:         msg = f"Unsupported SSHSIG hash algorithm: {hash_alg!r}"
 202:         raise ValueError(msg)
 203:     _validate_wire_pubkey(wire_pk)
 204:     raw_sig = _parse_sig_inner(sig_inner)
 205:     namespace = ns_bytes.decode("utf-8")
 206:     if not namespace:
 207:         msg = "Empty SSHSIG namespace"
 208:         raise ValueError(msg)
 209:     return wire_pk, namespace, raw_sig
# ...
 260:     valid_before: datetime | None = None
 261:     revoked = False
 262: 
 263:     for opt in _split_csv_quoted(options_str):
 264:         if opt == "revoked":
 265:             revoked = True
 266:             continue
 267:         if "=" not in opt:
 268:             msg = f"Unsupported allowed_signers option: {opt!r}"
 269:             raise ValueError(msg)
 270:         key, value = opt.split("=", 1)
 271:         key = key.strip()
 272:         value = value.strip()
 273:         if key == "namespaces":
 274:             ns_values = [item.strip() for item in value.split(",") if item.strip()]
 275:             if not ns_values:
 276:                 msg = "Empty namespaces option in allowed_signers"
 277:                 raise ValueError(msg)
 278:             namespaces = frozenset(ns_values)
 279:         elif key == "valid-after":
 280:             valid_after = _parse_openssh_time(value, field="valid-after")
 281:         elif key == "valid-before":
 282:             valid_before = _parse_openssh_time(value, field="valid-before")
 283:         else:
 284:             msg = f"Unsupported allowed_signers option: {key!r}"
# ...
 362:     entry: _AllowedSigner,
 363:     *,
 364:     namespace: str | None,
 365:     now: datetime,
 366: ) -> bool:
 367:     if entry.revoked:
 368:         return False
 369:     if entry.valid_after is not None and now < entry.valid_after:
 370:         return False
 371:     if entry.valid_before is not None and now >= entry.valid_before:
 372:         return False
 373:     return not (
 374:         namespace is not None and entry.namespaces is not None and namespace not in entry.namespaces
# ...
 397: def _extract_y_op(args: list[str]) -> tuple[bool, str | None]:
 398:     i = 0
 399:     while i < len(args):
 400:         a = args[i]
 401:         if a == "--":
 402:             return False, None
 403:         if a == "-Y":
 404:             if i + 1 >= len(args):
 405:                 return True, None
 406:             return True, args[i + 1]
 407:         if a.startswith("-Y") and len(a) > 2:  # noqa: PLR2004
 408:             return True, a[2:]
 409:         if a in _VALUE_FLAGS:
 410:             i += 2
 411:             continue
 412:         i += 1
 413:     return False, None
# ...
 647: def main(argv: list[str] | None = None) -> int:
 648:     """CLI entrypoint for the CI-only Ed25519 ssh-keygen shim."""
 649:     args = list(sys.argv[1:] if argv is None else argv)
 650:     has_y_flag, y_op = _extract_y_op(args)
 651:     if has_y_flag:
 652:         if y_op not in _ALLOWED_Y_VERBS:
 653:             sys.stderr.write(f"ssh-keygen: unsupported -Y operation: {y_op!r}\n")
 654:             return 1
 655:         if y_op == "sign":
 656:             return _cmd_sign(args)
 657:         if y_op == "find-principals":
 658:             return _cmd_find_principals(args)
 659:         if y_op == "check-novalidate":
 660:             return _cmd_check_novalidate(args)
 661:         return _cmd_verify(args)
 662:     return _cmd_keygen(args)
```

## 2. `scripts/ci/run_sonar_scan.py` (hardened container flags & read-only mounts) (`L380-L410` of `692`)
```python
 380:         else Path("/.dockerenv").is_file()
 381:         and os.environ.get("CI") == "true"
 382:         and os.environ.get("CI_RUNNER_SANDBOX_MODE") == "trusted-push"
 383:     )
 384: 
 385:     cmd: list[str] = [
 386:         resolved_docker,
 387:         "run",
 388:         "--rm",
 389:         "--cap-drop=ALL",
 390:         "--security-opt=no-new-privileges:true",
 391:         "--pids-limit=512",
 392:         "--read-only",
 393:         "--tmpfs",
 394:         "/tmp:rw,noexec,nosuid,nodev",  # noqa: S108
 395:         "-e",
 396:         "SONAR_TOKEN",
 397:     ]
 398:     if use_volumes_from:
 399:         cmd.extend(["--volumes-from", f"{socket.gethostname()}:ro", "-w", resolved_root])
 400:     else:
 401:         cmd.extend(["-v", f"{resolved_root}:/usr/src:ro", "-w", "/usr/src"])
 402: 
 403:     cmd.extend(
 404:         [
 405:             opts.scanner_image,
 406:             f"-Dsonar.host.url={SONAR_HOST_URL}",
 407:             "-Dsonar.working.directory=/tmp/scannerwork",
 408:             "-Dsonar.userHome=/tmp/.sonar",
 409:             f"-Dsonar.python.coverage.reportPaths={safe_cov_xml}",
 410:             f"-Dsonar.javascript.lcov.reportPaths={safe_lcov}",
```

## 3. `security/openvex.json` (future expiration timestamp & pinned purl) (`L7-L29` of `31`)
```json
   7:   "statements": [
   8:     {
   9:       "vulnerability": {
  10:         "@id": "https://nvd.nist.gov/vuln/detail/CVE-2026-137940",
  11:         "name": "CVE-2026-137940",
  12:         "aliases": [
  13:           "GHSA-rr9w-vmjp-9cg9"
  14:         ]
  15:       },
  16:       "timestamp": "2026-12-26T02:00:00Z",
  17:       "expiration": "2027-06-30T00:00:00Z",
  18:       "products": [
  19:         {
  20:           "@id": "pkg:pypi/pillow@13.0.0",
  21:           "identifiers": {
  22:             "purl": "pkg:pypi/pillow@13.0.0"
  23:           }
  24:         }
  25:       ],
  26:       "status": "not_affected",
  27:       "justification": "vulnerable_code_not_in_execute_path",
  28:       "impact_statement": "ThumbsUp-HQ/kanban does not import or execute PIL.ImageMath or PIL._imagingmath (enforced by AST regression test), and kanban/attachments/sniff.py strictly rejects TIFF uploads at magic-byte validation while raster decoding allowlists only PNG, JPEG, WEBP, GIF, and AVIF."
  29:     }
```
