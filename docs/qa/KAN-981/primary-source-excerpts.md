# KAN-981 Primary Source Excerpts (Verbatim, 1-Indexed)

Generated programmatically from disk via `read_text().splitlines()`.

## `scripts/capture_qa_screenshots.mjs:10-48` (validateConfig: fail-fast cookie, loopback HTTP, derived origin)
```text
10: function validateConfig(rawBaseUrl, rawSessionCookie) {
11:   let parsedUrl;
12:   try {
13:     parsedUrl = new URL(rawBaseUrl);
14:   } catch {
15:     throw new Error(`Invalid BASE_URL: ${rawBaseUrl}`);
16:   }
17:   if (parsedUrl.protocol !== "https:" && parsedUrl.protocol !== "http:") {
18:     throw new Error(`Unsupported BASE_URL scheme: ${parsedUrl.protocol}`);
19:   }
20:   if (parsedUrl.username || parsedUrl.password) {
21:     throw new Error("BASE_URL must not contain embedded credentials");
22:   }
23:   const normalizedHost = parsedUrl.hostname.replace(/^\[|\]$/g, "").toLowerCase();
24:   if (!normalizedHost) {
25:     throw new Error("BASE_URL must include a hostname");
26:   }
27:   if (parsedUrl.protocol === "http:" && !LOOPBACK_HOSTS.has(normalizedHost)) {
28:     throw new Error(
29:       `Refusing to inject session cookie over plaintext HTTP host '${normalizedHost}'. ` +
30:         "Use HTTPS or a loopback host (127.0.0.1, localhost, [::1]).",
31:     );
32:   }
33:   const sessionCookie = rawSessionCookie.trim();
34:   if (!sessionCookie) {
35:     throw new Error(
36:       "SESSION_COOKIE environment variable is required and must be non-empty.",
37:     );
38:   }
39:   if (/[\x00-\x20\x7f]/.test(sessionCookie)) {
40:     throw new Error("SESSION_COOKIE contains invalid control or whitespace characters.");
41:   }
42:   return {
43:     baseUrl: parsedUrl.origin,
44:     cookieDomain: normalizedHost,
45:     cookieSecure: parsedUrl.protocol === "https:",
46:     sessionCookie,
47:   };
48: }
```

## `docs/tickets/publish_to_board.py:154-184` (validate_server_url: HTTPS/loopback, no query/fragment/bad port)
```text
154: def validate_server_url(raw_url: str) -> str:
155:     """Require HTTPS URLs (or loopback-only HTTP) with no embedded credentials."""
156:     clean = raw_url.strip()
157:     if not clean or _has_surrogates_or_controls(clean):
158:         msg = "Invalid server URL."
159:         raise ValueError(msg)
160:     parsed = urllib.parse.urlsplit(clean)
161:     if parsed.scheme not in {"http", "https"}:
162:         msg = f"Unsupported server URL scheme: {parsed.scheme or '<empty>'}"
163:         raise ValueError(msg)
164:     if not parsed.netloc or not parsed.hostname:
165:         msg = "Server URL must include a hostname."
166:         raise ValueError(msg)
167:     if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
168:         msg = "Server URL must not embed credentials."
169:         raise ValueError(msg)
170:     if parsed.query or parsed.fragment:
171:         msg = "Server URL must not include query or fragment components."
172:         raise ValueError(msg)
173:     try:
174:         _ = parsed.port
175:     except ValueError as exc:
176:         msg = "Server URL contains an invalid port."
177:         raise ValueError(msg) from exc
178:     host_lower = parsed.hostname.lower().strip("[]")
179:     if parsed.scheme == "http" and host_lower not in LOOPBACK_HOSTS:
180:         msg = (
181:             "Insecure http:// server URL is only allowed for loopback hosts "
182:             f"(127.0.0.1, localhost, ::1), got: {host_lower}"
183:         )
184:         raise ValueError(msg)
```

## `docs/tickets/publish_to_board.py:319-334` (NoRedirectHandler: block cross-origin x-api-key forwarding)
```text
319: class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
320:     """Refuse all HTTP redirects so x-api-key headers are never forwarded cross-origin."""
321: 
322:     def redirect_request(
323:         self,
324:         req: urllib.request.Request,
325:         fp: Any,
326:         code: int,
327:         msg: str,
328:         headers: Any,
329:         newurl: str,
330:     ) -> urllib.request.Request | None:
331:         del req, fp, headers, newurl
332:         err_msg = f"HTTP redirect ({code} {msg}) refused for security"
333:         raise RuntimeError(err_msg)
334: 
```

## `scripts/drain_cancelled_gate_queue.py:139-158` (_RC_CONTRADICTION_RE & _BENIGN_ZERO_METRIC_RE)
```text
139: _RC_CONTRADICTION_RE: Final[re.Pattern[str]] = re.compile(
140:     r"(?i)\b(?:"
141:     r"NEEDS[\s_-]*WORK"
142:     r"|NOT[\s_-]*READY"
143:     r"|NOT[\s_-]*APPROVED"
144:     r"|FAIL(?:ED|URES?|ING)?(?!(?:-(?:closed|safe)(?![A-Za-z0-9_-])))"
145:     r"|ERROR(?:S)?"
146:     r"|BROKEN"
147:     r"|VETO(?:ED)?"
148:     r"|DENIED"
149:     r"|UNVERIFIED"
150:     r"|INCOMPLETE"
151:     r"|REJECT(?:ED|ING)?"
152:     r"|HOLD"
153:     r"|BLOCK(?:ED|ING)"
154:     r")\b"
155: )
156: _BENIGN_ZERO_METRIC_RE: Final[re.Pattern[str]] = re.compile(
157:     r"(?im)(?<!\bnot )(?<!\bnever )\b(?:no|zero|0)[ \t]+(?:blocking|errors?|failures?)\b"
158: )
```

## `scripts/drain_cancelled_gate_queue.py:173-179` (_STRUCTURED_READY_RE)
```text
173:     r"(?m)(?:^[ \t]*(?:[-*][ \t]+)?\*{0,2}"
174:     r"(?i:verdict|production[ \t]+readiness|deployment[ \t]+status|status)"
175:     r"\*{0,2}[ \t]*[:=][ \t]*\*{0,2}READY\*{0,2}[.!]*[ \t]*$"
176:     r"|^[ \t]*(?:[-*][ \t]+)?\*{0,2}READY\*{0,2}[.!]*[ \t]*$)"
177: )
178: _INT_RE: Final[re.Pattern[str]] = re.compile(r"\A-?(?:0|[1-9][0-9]*)\Z")
179: _FLOAT_RE: Final[re.Pattern[str]] = re.compile(r"\A-?(?:0|[1-9][0-9]*)\.[0-9]+\Z")
```

## `scripts/drain_cancelled_gate_queue.py:412-439` (_validate_contained_cli_path)
```text
412: def _validate_contained_cli_path(
413:     raw_path: str,
414:     *,
415:     label: str,
416:     check_parent_for_containment: bool,
417:     cwd: Path | None = None,
418: ) -> Path:
419:     """Validate a CLI path against traversal, symlinks, control chars, and escapes."""
420:     clean = _validate_clean_text(raw_path, label=label)
421:     path_obj = Path(clean)
422:     if ".." in path_obj.parts:
423:         msg = f"Directory traversal '..' rejected in {label}: {clean}"
424:         raise ConfigValidationError(msg)
425:     base_dir = cwd if cwd is not None else Path.cwd()
426:     candidate = path_obj if path_obj.is_absolute() else base_dir / path_obj
427:     _reject_symlink_components(candidate, label=label)
428:     real_base = Path(os.path.realpath(base_dir))
429:     allowed_roots: tuple[Path, ...] = (real_base,)
430:     if cwd is None:
431:         real_repo = Path(os.path.realpath(Path(__file__).resolve().parents[1]))
432:         if real_repo != real_base:
433:             allowed_roots = (real_base, real_repo)
434:     probe = candidate.parent if check_parent_for_containment else candidate
435:     real_probe = Path(os.path.realpath(probe))
436:     if not any(real_probe == root or root in real_probe.parents for root in allowed_roots):
437:         msg = f"{label} escapes allowed root directory: {clean}"
438:         raise ConfigValidationError(msg)
439:     return candidate
```

## `scripts/sync_wiki_bundle.py:188-209` (_validate_svg_bytes)
```text
188: def _validate_svg_bytes(svg_bytes: bytes, *, path: Path) -> None:
189:     """Parse SVG strictly and reject scripts, DTD/entities, handlers, and external URIs."""
190:     if b"\x00" in svg_bytes or svg_bytes.startswith(_SVG_BOMS):
191:         msg = f"Unsafe active content rejected in SVG asset: {path}"
192:         raise ValueError(msg)
193:     try:
194:         decoded = svg_bytes.decode("utf-8")
195:     except UnicodeDecodeError as exc:
196:         msg = f"Unsafe active content rejected in SVG asset: {path}"
197:         raise ValueError(msg) from exc
198:     if _SVG_DTD_RE.search(decoded):
199:         msg = f"Unsafe active content rejected in SVG asset: {path}"
200:         raise ValueError(msg)
201:     try:
202:         root = ET.fromstring(decoded)  # noqa: S314 - DTD/ENTITY rejected; stdlib-only parser
203:     except ET.ParseError as exc:
204:         msg = f"Unsafe active content rejected in SVG asset: {path}"
205:         raise ValueError(msg) from exc
206:     if _xml_local_name(root.tag) != "svg":
207:         msg = f"Unsafe active content rejected in SVG asset: {path}"
208:         raise ValueError(msg)
209:     for elem in root.iter():
```

## `scripts/sync_wiki_bundle.py:1598-1616` (_resolve_allowed_cli_path)
```text
1598: def _resolve_allowed_cli_path(raw_path: str, *, label: str) -> Path:
1599:     _check_raw_cli_text(raw_path, label=label)
1600:     raw_obj = Path(raw_path)
1601:     if ".." in raw_obj.parts:
1602:         msg = f"Directory traversal '..' rejected in {label}: {raw_path}"
1603:         raise ValueError(msg)
1604:     _reject_symlink_path(raw_obj, label=label)
1605:     candidate = raw_obj if raw_obj.is_absolute() else Path.cwd() / raw_obj
1606:     _reject_symlink_path(candidate, label=label)
1607:     real_target = os.path.realpath(candidate)
1608:     allowed_roots = (
1609:         os.path.realpath(_REPO_ROOT_ANCHOR),
1610:         os.path.realpath(Path.cwd()),
1611:     )
1612:     for root_dir in allowed_roots:
1613:         if real_target == root_dir or real_target.startswith(root_dir + os.sep):
1614:             return Path(real_target)
1615:     msg = f"{label} escapes allowed roots: {raw_path}"
1616:     raise ValueError(msg)
```
