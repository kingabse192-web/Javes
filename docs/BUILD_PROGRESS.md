# Javes Build Progress

**Last updated:** Four-stage task planner from the five-project upstream
study (`core/planner.py` + `main.py --plan` + `docs/UPSTREAM_STUDY.md`) —
116 pytest + 84 HTTP green, five real-model defects found and fixed, Dec 15 2026.

## Environment honesty

The development workspace is **Linux / WSL2** (Python 3.12 in `Javes/.venv`,
8 cores, ~3.6 GB RAM visible). It is **not** a Windows desktop. Native Windows
hardware tests (microphone, speaker, screen control, GGUF file picker,
installers) are **PENDING** and must never be reported as passed. The real
GGUF brain (`Llama-3.2-1B-Instruct-Q4_K_M.gguf`) is present and loads here.

## Stage status

| Stage | Status |
|---|---|
| 0 Requirements / architecture | done (this spec supersedes `MASTER_PROMPT.txt`) |
| 1 Development environment | done on Linux/WSL; native Windows setup pending |
| 2 Project structure / config | done from prior work |
| **3 Security foundation** | **done and regression-tested this session** |
| 4 Universal model manager / main brain | existing basic brain + model scan; universal manager pending |
| 5 Local memory | existing SQLite short/long memory; management UI pending |
| 6 Tool router / LLM tool calling | hardened this session; 42 tools |
| 7 Basic tools | done (hardened file/app/shell paths) |
| 8 Voice | implemented; hardware-unverified on this machine |
| 9 Screen vision / computer control | implemented; emergency-aware; hardware pending |
| 10 Developer / multi-agent | basic implementation exists |
| 11 Personal / business integrations | basic implementations exist, mostly disabled |
| 12 Telegram | implemented; approval flow hardened this session |
| 13 Premium command center | legacy amber HUD exists; futuristic redesign pending |
| 14 Testing / optimisation | security suite done; full matrix pending |
| 15 Windows assembly | pending (cannot be verified on Linux) |

## Stage 3: defects rechecked against actual source and fixed

| Area | Finding (confirmed from source) | Fix | Evidence |
|---|---|---|---|
| Permission Engine | Mutable policy metadata | Frozen dataclass + frozensets | `test_policy_is_immutable` |
| Permission Engine | `require_confirmation=False` silently allowed MEDIUM | MEDIUM always confirms unless exact tool allowlist | `test_medium_always_requires_confirmation...` |
| Permission Engine | Broad command-prefix allowlisting | Token-based danger keywords + structured command rules | `test_command_structure_escalates...` |
| Permission Engine | Confirmation flags inconsistent for SAFE tools | SAFE deterministic allow, no prompt | `test_safe_tools_never_invoke_approver` |
| Permission Engine | Path traversal / symlink race | Symlink-aware checks + `O_NOFOLLOW`/dirfd opens | `test_symlink_escape_blocked`, `test_write_file_cannot_escape_sandbox` |
| Permission Engine | App allowlist by name only | Exact normalized name mapping, no `shell=True` fallback | `test_app_allowlist_is_exact_not_substring` |
| Tool Router | Duplicate registration silently replaced handler | `ToolRegistrationError` | `test_duplicate_registration_is_rejected` |
| Tool Router | Mutable registered definitions | Read-only mapping + detached spec copies | `test_specs_are_detached_copies` |
| Tool Router | Incomplete argument constraints | Strict signature validation/coercion | `test_strict_argument_validation` |
| Tool Router | Executor context-manager timeout could wait for handler | Daemon-thread bounded wait, no executor shutdown wait | `test_dispatch_timeout_does_not_block_caller` |
| Tool Router | Authorization confused with execution success | Separate `approved` / `executed` audit records with real `ok` | `test_execution_outcome_is_audited_separately` |
| Tool Router | Audit failure could still execute | Fail-closed: execution blocked when audit write fails | `test_audit_failure_blocks_execution` |
| Approval Manager | `bool(handler(req))` unsafe coercion | Strict decision enum; arbitrary values denied + audited | `test_arbitrary_truthy_handler_response_is_denied` |
| Approval Manager | Caller-supplied identity | Process-generated credentials bound at registration | `test_resolve_requires_authenticated_credential` |
| Approval Manager | Short request IDs | `secrets.token_urlsafe(24)` | `test_request_ids_are_long_and_unique` |
| Approval Manager | Approval/timeout races | First-decision-wins under lock; timeout explicitly audited | `test_first_resolution_wins_race`, `test_approval_timeout_denies` |
| Approval Manager | Incomplete argument binding | SHA-256 of canonical args; `matches_args()` | `test_request_bound_to_exact_arguments` |
| Approval Manager | Unbounded pending/history; handler deadlines | Limits + bounded handler join | `test_pending_and_history_are_bounded` |
| Emergency Stop | No implementation at all | Global controller: blocks tools, cancels approvals, stops audio/screen/shell loops, audited | `test_emergency_stop_*` (7 tests) |
| Emergency Stop | Public/bool resets | Token + exact phrase, CSRF on HUD, interactive CLI | `test_emergency_reset_requires_token_and_exact_phrase` |
| Audit Logger | No secret redaction | Precise nested redaction at write time | `test_secrets_redacted_at_rest` |
| Audit Logger | Overly broad sensitive-key matching | Word-token key normalisation | manual probe (`monkey`/`keyboard` not redacted) |
| Audit Logger | Unbounded `recent()` | Clamped to 500 | `test_recent_reads_are_bounded` |
| Audit Logger | No integrity chain | SHA-256 prev/hash chain + `verify_chain()` | `test_integrity_chain_detects_tampering` |
| Audit Logger | Thread-only locking | `flock`/`msvcrt` cross-process lock | `test_concurrent_instances_keep_one_chain` |
| Audit Logger | No rotation | Size-based rotation with carried hash anchor | `test_rotation_preserves_hash_chain` |
| Audit Logger | Disk-full behavior unclear | `AuditWriteError`, fail closed | `test_audit_failure_blocks_execution` |

Also added: retroactive migration of the pre-existing legacy audit DB
(hash backfill + redaction of historical rows) — verified on the real
`logs/audit.sqlite3` (120 records; chain reports `ok`).

## Modified / created files (Stage 3)

New: `security/redaction.py`, `security/approval.py`, `security/emergency.py`,
`security/paths.py`, `tests/test_security.py`, `docs/BUILD_PROGRESS.md`.

Rewritten: `security/audit.py`, `security/permissions.py`,
`core/tool_router.py`.

Integrated: `main.py`, `hud.py`, `tools/basic.py`, `tools/remote.py`,
`tools/computer_control.py`, `tools/screen_vision.py`, `core/voice_loop.py`,
`README.md`.

## Test evidence (actual commands and results, Linux/WSL2)

```
.venv/bin/python -m pytest -q
.............................................................     [100%]
61 passed in 10.93s
```

```
.venv/bin/python main.py --check
Brain model loaded: True | Tools registered: 42 | Long-term memories: 4
Emergency Stop: inactive | Audit integrity: ok (120 records)
```

```
.venv/bin/python main.py --say "what is 17 times 23 plus 100"
17 * 23 + 100 = 491
```

Live HUD integration (real local HTTP server, not a mock):
- `/api/status` → model_loaded True, 42 tools, audit_integrity True.
- `/api/emergency/stop` without CSRF → 403; with CSRF → 200; status stopped True.
- Wrong reset phrase → 403; exact phrase + CSRF → 200; status stopped False.
- Dangerous tool `delete_file` produced a real pending approval, was approved
  through `/api/approve`, actually deleted the file, and the audit chain still
  verified.

## Outstanding / incomplete (honest)

- Native Windows: all hardware tests, GGUF file-picker upload, installers.
- Universal model manager (Hugging Face exact-filename downloads, backend
  adapters, compatibility inspector, role assignment, benchmarks) not yet built.
- Premium futuristic command center not yet built (current HUD is the older
  dependency-free amber design).
- Full multi-agent, integrations and voice hardware verification pending.
- Process isolation for arbitrary in-process tools is cooperative only; shell
  commands are terminated as child processes on Emergency Stop.

## Verification round: "can it communicate and do tasks?" (post-Stage 3)

Live end-to-end testing against the real GGUF model found and fixed four
defects that source review alone had missed:

1. **Plain chat never completed.** `main.py --say "Hello..."` produced no
   reply after 480 s (28 min CPU). Measured causes: generation runs at
   ~1-3 s/token on this CPU, `max_tokens` was 512 per ReAct step (x4 steps),
   no stop sequences existed, and the GBNF tool grammar was applied to *every*
   call (~2x slower per token). Fixes in `core/brain.py`:
   `STOP_SEQUENCES` (`<|eot_id|>`, `<|end_of_text|>`, `<|eom_id|>`) passed to
   `create_chat_completion` in both `chat()` and `generate()`; grammar changed
   to a **repair-only fast path** (plain pass first, grammar retry only when
   brace-JSON fails to parse); `config.json` `brain.max_tokens` 512 -> 256;
   system prompt rules 2/7 strengthened (brevity + authoritative memory).
   Result: same greeting completes in **146.7 s** (verified, real model).
2. **Every shell task crashed.** `tools/basic.py run_terminal` called
   `subprocess.Popen(..., capture_output=True)` - `capture_output` is a
   `subprocess.run`-only argument, so any approved shell command raised
   `TypeError` (no test ever executed the function, only its risk
   classification). Fixed to `stdout/stderr=PIPE`; also hardened the timeout
   branch (`(stderr or "") + ...` TypeError when a hung command produced no
   output). Regression test added.
3. **Memory recall failed.** `what is my name?` returned "I don't have any
   information about your name" although `context_block()` correctly injected
   `- my name is Sam`. The 1B model ignored unsignposted context; rule 7 now
   states memory facts are ground truth. Verified: answer is now
   "Your name is Sam."
4. **Junk fact from `_auto_remember`.** For "remember my name is Sam" the
   auto-extractor stored the whole sentence (including the word "remember")
   before the explicit path stored the clean fact. `App.handle` now handles
   the explicit `remember ` prefix first.

### Verification battery (all real, Linux/WSL2, actual commands)

```
.venv/bin/python main.py --say "Hello Javes. Introduce yourself..."
  -> reply in 146.7 s (was: no output after 480 s)
.venv/bin/python main.py --say "what time is it?"      -> 02:04 PM EAT
.venv/bin/python main.py --say "what is 17 times 23 plus 100?"
  -> 17 * 23 + 100 = 491
printf 'yes\n' | ... --say "write a file called task_demo.txt"
  -> [PERMISSION] write_file (medium) -> approved -> wrote 958 chars
... --say "read the file task_demo.txt"                -> full content returned
... --say "Open README.md and tell me what this project is called."
  -> model called read_file itself, answered from the README
printf 'yes\n' | ... --say "run echo hello from Javes"
  -> [PERMISSION] run_terminal (medium) -> "hello from Javes"
... --say "remember my name is Sam"                    -> Noted.
... --say "what is my name?"                           -> Your name is Sam.
... --say "delete file called task_demo.txt" </dev/null
  -> denied (fail-closed), file intact
printf 'yes\n' | ... --say "delete file called task_demo.txt"
  -> deleted (approved dangerous-action round-trip)
... --say "search for OpenAI releases"                 -> ran auto-approved,
  -> "No results" (this sandbox has no outbound network)
```

### Test evidence

```
.venv/bin/python -m pytest -q
.................................................................  [100%]
65 passed in 2.57s   (61 Stage-3 tests + 4 new regression tests)
```

```
.venv/bin/python main.py --check
Brain model loaded: True | Tools registered: 42
Emergency Stop: inactive | Audit integrity: ok (148 records)
```

New regression tests: `test_brain_chat_uses_stop_sequences_and_fast_path`,
`test_brain_chat_grammar_repairs_invalid_tool_json`,
`test_brain_chat_valid_tool_json_skips_grammar` (fake LLM, no model needed),
`test_run_terminal_actually_executes` (real subprocess).

### Known limitations after this round

- No outbound network in this verification sandbox: web search returns
  "No results"; real network behaviour must be re-tested on the target PC.
- Voice/mic/speaker/wake word/OCR/screen remain PENDING (Windows-only).
- Grammar repair regenerates the reply once when the model emits broken
  tool JSON (rare; costs one extra generation).
- `generate()` still allows up to `max(max_tokens, 1024)` tokens for file
  bodies; stop sequences now bound it in practice.

## HUD flagship redesign (glassmorphism, post-verification round)

`hud.py` was restyled in place — no content, section, ID, API call, or JS
handler was removed (guarded by `test_hud_page_renders_and_preserves_content`).
Design standards applied:

- **Glass surfaces**: every card/console/header/approval uses
  `backdrop-filter:blur(16px) saturate(150%)`, `1px solid rgba(255,255,255,.10)`
  borders, `inset 0 1px 0` inner highlights and 3-4 layer soft drop shadows
  (`--shadow-1/--shadow-2`). 12 blur declarations total; the 40+ tool chips
  deliberately use a solid tint (no per-chip blur) to protect low-end GPUs.
- **Controls**: gradient buttons with inset highlight, glow hover shadows,
  `scale(0.98)` press states, `cubic-bezier(.34,1.32,.5,1)` spring easing and a
  shimmer sweep (`::after` translateX) on Send/Approve; inputs get border-glow
  focus rings (`0 0 0 3px` + amber outer glow).
- **Motion**: `--ease:cubic-bezier(.2,.8,.25,1)` throughout, staggered
  fade-in-up reveals (IntersectionObserver, 80 ms stagger, content stays
  visible without JS), per-bubble `msg-in` entrance, existing orb/sigil
  animations kept; full `prefers-reduced-motion` neutralisation.
- **Background**: five ambient radial glows (mesh) + original scanlines kept.
- **Typography**: `Inter, "Plus Jakarta Sans", Geist, system-ui...` stack
  (zero external font requests — local-first), tightened heading tracking
  (.42em→.3em brand, .24em→.16em section labels), balanced card padding
  (14/16→18/20), custom thin scrollbars, `:focus-visible` rings,
  new 640 px breakpoint (640/960 breakpoints preserved).
- **Defect fixed (pre-existing)**: `.reset` sets `display:flex`, which beats
  the UA `[hidden]{display:none}` rule, so the emergency-reset panel was never
  actually hidden (original design had the same bug). Added `.reset[hidden]{
  display:none; }`, guarded by both the pytest spec list and a real-browser
  offsetParent check.

### HUD test evidence (real server, real model)

```
.venv/bin/python -m pytest -q
..........................................................  [100%]
66 passed in 2.35s        (65 + new HUD page regression test)

live HTTP suite (/tmp/opencode/hud_http_test.py, real hud.py on :8766):
==== 36 passed, 0 failed ====
  page 200 [242 ms cold / 2 ms warm, 30 KB], all design markers present,
  zero external resources, CSRF stop/reset/approve 403s enforced,
  emergency stop->wrong phrase denied->exact phrase reset,
  approval round-trip approve (file deleted) + deny (file intact),
  reflex ask "491" in 2 ms, empty message handled.

node --check on extracted page JS: OK
static perf: 26,157 B single document, 0 external requests, 0 libraries,
  10 transitions (transform/box-shadow/border-color/filter/background only —
  no width/height/top/left animation), 5 @keyframes, 3 small pollers.
```

## Relocation to Windows Desktop + GitHub auto-sync (Dec 9, 2026)

The project moved from the WSL filesystem (`/home/ab/Javes`, 4.17 GB) to the
Windows 11 Desktop so it is directly visible/editable from Windows:

```
/mnt/c/Users/aho ami/Desktop/Javes     (C:\Users\aho ami\Desktop\Javes)
```

- **Copy**: `rsync -rltD --no-perms --no-owner --no-group --partial`
  exit 0; 4,172,272,923 bytes / 14,801 items; dry-run after the copy shows
  only `.git/index` mtime (no content differences). Source kept until all
  destination tests pass, then removed (verified move).
- **Git**: `core.fileMode=false` set locally (DrvFs reports fake exec bits;
  content was byte-identical — `git diff` showed mode-only changes).
  Tree matches `30f6b89` plus the user's own untracked scratch files
  (`hello.py`, `greet.py`, `greet2.py`, `_test_load.py`, `images.jpg`,
  `index.html`, `site.html`) which the sync commits per request.
- **venv**: 36 scripts in `.venv/bin` re-shebang'd from `/home/ab/Javes/.venv`
  to the Desktop path (0 remaining references). `pyvenv.cfg` `home` points to
  the uv-managed Python outside the project, so the venv survives source
  deletion. A stale Windows-style venv (`Scripts/`, `Lib/site-packages`,
  Oct/Nov 2026) pre-existed in the destination and was merged into, not
  removed; Windows-native venv setup stays a pending task.
- **Exec on /mnt/c verified**: shell script + ELF binary both run.
- **Sync tooling** (committed in `30f6b89`):
  - `javes_sync.sh` — one-shot (`git add -A`, commit, `pull --rebase
    --autostash`, push) or `--watch` daemon (90 s interval).
  - `Sync-Javes.bat` — Windows double-click → runs the sync script under WSL.
  - Auto-sync watcher is live: `javes_sync.sh --watch` runs as a detached
    daemon (90 s interval) so every change made in the Desktop folder is
    committed and pushed to GitHub automatically; one-shot syncs remain
    available manually or via `Sync-Javes.bat`. Verified end-to-end: a docs
    edit appeared on remote `main` with no manual git command.

### Destination test evidence (Desktop copy, Dec 9, 2026)

```
/mnt/c/.../Javes/.venv/bin/python -m pytest -q
..........................................................  [100%]
66 passed in 41.59s        (DrvFs is ~18x slower than ext4; all green)

/mnt/c/.../Javes/.venv/bin/python main.py --check
  Audit integrity     : ok (154 records)

HUD page render (hud._PAGE.format): 25,312 bytes, design markers present
  (backdrop blur, .reset[hidden] fix, IntersectionObserver reveal)
```

Live HTTP suite re-run at the destination against the real server
(`.venv/bin/python /tmp/opencode/hud_http_test.py`, port 8766):

```
=== RESULT: 84 passed, 0 failed ===
  page 200 + 32-hex csrf on <body data-csrf>, all 9 design specs,
  all content sections, all 9 JS handlers, all 6 endpoints wired,
  zero external resources, audit chain intact (154 records),
  calc reflex "491" answered in 0.01 s (no model),
  CSRF gates: approve/stop/reset w/o + wrong token -> 403,
  approval round-trip: approve -> file deleted; deny -> file intact;
    pending empty after both resolutions; unknown id -> 404,
  emergency: stop -> status stopped -> wrong phrase 403 ->
    exact phrase "RESET EMERGENCY STOP" 200 -> status cleared,
  unknown GET/POST -> 404, DELETE -> 501, malformed JSON -> 2xx/4xx.
```

pytest (66 passed, 63.69 s) and the HTTP suite (84 passed) were both
re-run after the favicon change — unchanged, no regression.

Both live-test harnesses are now committed for reruns —
`tests/hud_http_suite.py` (real-server HTTP suite, port 8766) and
`tests/hud_browser_perf.py` (Playwright perf suite, port 8767) — since the
originals lived only in ephemeral /tmp. Playwright's perf suite needs the
external stack noted below (venv + Chromium + NSS libs); the HTTP suite
needs only the project venv.

Playwright browser perf suite (FCP/LCP/CLS, console errors, 375/768/1440
overflow, hover glow/press scale/focus, stagger, reduced motion, screenshots)
re-run at the destination after the favicon fix — full result:

```
$ LD_LIBRARY_PATH=/tmp/opencode/nss/extract/usr/lib/x86_64-linux-gnu \
    /tmp/opencode/perfvenv312/bin/python /tmp/opencode/hud_browser_perf.py
=== RESULT: 20 passed, 0 failed ===
  metrics: load 494 ms, FCP 981 ms (<3000), LCP 981 ms (<5000), CLS 0
  backdrop-filter computed blur; no horizontal overflow @375/768/1440
  hover glow (box-shadow changes); press: :active matches while held and
    scale(.98) applies (bounded poll: headless Chromium only advances
    CSS transitions as frames are produced, so a fixed 300 ms hold reads
    a stale start value — product CSS verified correct at ~180 ms)
  keyboard focus lands + focus-visible ring; reveal JS ran (.reveal >=3,
    data-delay >=3 distinct steps); reduced-motion: reveals skipped and
    content visible; font stack Inter/Jakarta/Geist;
  zero console/page errors (favicon is now an inline data: URI in hud.py
    head — no request, no 404)
  screenshots (committed under docs/perf_shots/): hud_375.png,
    hud_768.png, hud_1440.png, hud_desktop_final.png,
    hud_reduced_motion.png (visually audited)
```

Real-browser stack: Playwright 1.49.1 (exact wheel 44,163,300 B, zip
validated) driving the full Chromium 131 binary from
`~/.cache/ms-playwright/chromium-1148` via `executable_path` (Playwright
1.49 headless default wants a separate headless-shell build we don't have);
NSS libs from `/tmp/opencode/nss`. Server under test: real `hud.py` on
:8767 started by the suite itself. This is a Linux/WSL-side browser test —
it does not cover Windows-only rendering.

## One-click bootstrap launcher (Dec 10, 2026)

Two new files. Nothing existing was modified, deleted or rewritten — the
Batch-1 hold on `security/{redaction,approval,emergency,paths}.py` is intact
(`git diff 36db5b3..HEAD` empty for those four files).

| file | lines | bytes | sha256 |
|---|---|---|---|
| `Start-Javes.bat` (CRLF, 56/56 lines) | 56 | 1872 | `9fd4bdd9fe208bcc306c6f4422b842ee74aec8ac4c323e3e79a5b5c1a690b5af` |
| `javes_bootstrap.sh` (LF, executable) | 310 | 11524 | `467932cf643088f066eb54d8b14e2c221cd8ca8ecb4e74e230f1177663f7f986` |

**What it does** — one file to double-click (`Start-Javes.bat`):

1. already running on `:8765`? open the browser and exit
2. `where wsl` + `wsl -d Ubuntu -- true`; if either fails, print the exact
   admin command (`wsl --install -d Ubuntu`) and the restart instruction
3. map the folder with `%~dp0` (trailing `\` stripped) + `wslpath -a`, so no
   username or Desktop path is hardcoded — the space in `aho ami` is handled
4. `wsl -d Ubuntu -- bash -c "cd '<dir>' && exec bash ./javes_bootstrap.sh %*"`
   — `bash` in front of the script means it works even if the exec bit was
   lost on a fresh clone; `%*` forwards `--check` / `--voice`

`javes_bootstrap.sh` (inside WSL) then checks, in order, and installs only
what is missing:

| group | items | action when missing |
|---|---|---|
| system | `git`, `curl`, `ffmpeg`, `tesseract-ocr`, `portaudio19-dev` | `sudo apt-get update && apt-get install -y` (exact command printed if sudo needs a password) |
| python | `uv`, `.venv` Python 3.10–3.12 | `curl astral.sh/uv/install.sh`, then `uv venv [--clear] --python 3.12 .venv` |
| llama-cpp | `import llama_cpp` | prebuilt CPU wheel first, source rebuild (`CMAKE_ARGS=-DGGML_NATIVE=OFF -DLLAMA_CURL=OFF`) only if that fails |
| packages | all 14 in `requirements.txt` (checked by `importlib.metadata`, `llama-cpp-python` reported by its own import check) | `uv pip install -r requirements.txt`, retried once |
| model | `models/llm/Llama-3.2-1B-Instruct-Q4_K_M.gguf` (≥ 760,000,000 B + `GGUF` magic) | `scripts/download_models.py --brain` (resumes, 20 retries) |
| config | `config.json` | reported only |
| port | 8765 busy + answers HTTP → already running, open browser; busy + silent → stop the other program |
| launch | `exec .venv/bin/python hud.py --host 0.0.0.0 --port 8765`, browser opened once the HUD answers |

`build-essential`/`cmake`/`ninja-build` are deliberately **not** checked
up-front: they are only needed for the llama-cpp source-rebuild fallback,
which installs them itself (pip `cmake` + `ninja`).

### Test evidence (real commands, this machine)

```
$ ./javes_bootstrap.sh --check ; echo $?
   [ok]      system: git / curl
   [MISSING] system: ffmpeg, tesseract-ocr, portaudio19-dev
   [ok]      uv 0.13.7, virtualenv Python 3.12.14, llama-cpp-python
   [ok]      all 14 requirements.txt packages
   [ok]      brain 807694176 bytes, config.json present
   3 item(s) missing ... Re-run WITHOUT --check to install them.
1

$ cmd.exe /c "Start-Javes.bat" --check < /dev/null ; echo $?     # real Windows cmd.exe
Checking what Javes needs and installing anything missing...
   ... identical report, project folder resolved to
   /mnt/c/Users/aho ami/Desktop/Javes
Javes stopped with an error (code 1). See the messages above.
1          (real 0m8.691s)

$ JAVES_NO_BROWSER=1 ./javes_bootstrap.sh        # real launch, fast path
== Installing system packages: ffmpeg tesseract-ocr portaudio19-dev ==
   [warn]    sudo needs a password here. Run once by hand:
   [warn]      sudo apt-get install -y ffmpeg tesseract-ocr portaudio19-dev
== Starting JAVES HUD  ->  http://127.0.0.1:8765 ==
HUD UP;  curl http://127.0.0.1:8765/  ->  http=200 bytes=29985, <title>Javes</title>

$ # browser-wait logic in isolation (no browser opened)
listening after 46s ; patient curl -> http=200 time=12.769s ; BrokenPipe count: 0

$ ./.venv/bin/python -m pytest -q        -> 66 passed in 64.61s
$ ./.venv/bin/python tests/hud_http_suite.py  -> 84 passed, 0 failed (62.64s)
$ bash -n javes_bootstrap.sh             -> OK ;  file Start-Javes.bat -> DOS batch file, CRLF
```

`cmd.exe`, `wsl.exe` and `powershell.exe` are the real Windows binaries
reached through WSL interop, so the batch parser, `%~dp0`, `wslpath` and the
WSL hop were genuinely executed by Windows — but this is **not** a test on a
Windows desktop session.

### Honest gaps for this batch (PENDING)

- **Browser auto-open** (`powershell.exe Start-Process`) was deliberately
  suppressed with `JAVES_NO_BROWSER=1` so automated runs would not pop windows
  on the real desktop — **not yet verified** end to end.
- **Double-click UX** (console window, `pause`, Ctrl+C to stop the HUD) not
  verified interactively.
- **`sudo apt-get` install branch** not exercised: this workspace has no
  passwordless sudo, so it took the warn branch and printed the exact command.
- **Fresh-machine path** (uv install, `uv venv` creation, first model
  download) not exercised on a clean machine; the steps mirror `setup.sh`,
  which is what originally built this environment.
- **Browser perf suite (20)** not re-run this batch: no UI or Python product
  code changed (only two new launcher files), and the Playwright venv + NSS
  libs in `/tmp/opencode` were wiped by a restart.
- The pure **Windows-native** route (`setup.bat` / `install.bat` / `run*.bat`)
  remains unverified.

## Four-stage task planner, from the five-project upstream study (Dec 15, 2026)

Takes the single best idea from each of the five JARVIS-like projects and
builds it into JAVES. Full per-project breakdown, licences and what was
rejected: `docs/UPSTREAM_STUDY.md`.

### What this batch added

| Path | Lines | SHA256 |
|---|---|---|
| `core/planner.py` (new) | 741 | `abfd510d23a80f3c2f7c0613b328d8b5903451e7e9b553fbbb685a6d59bae4f7` |
| `tests/test_planner.py` (new) | 704 | `e7276a14b24ed15f216dc3687049b45944588abef8af39984f8966edfb8b3d2b` |
| `main.py` (modified, +17) | 535 | `790e81dfb56b47be5d48f23793cb96e9b49f478e03fd30bbdf78042b979a7567` |
| `docs/UPSTREAM_STUDY.md` (new) | 229 | `30f15ed077d415dfae8b535ffc01a56c599f0a151e31a5d34d10435332631b33` |

- **`core/planner.py`** — the HuggingGPT four-stage pipeline adapted to
  JAVES' own 42 tools: `decompose()` (Stage 1) → `select_tool()` (Stage 2) →
  `execute()` (Stage 3, per-level `ThreadPoolExecutor`) → `synthesize()`
  (Stage 4). Derived from `microsoft/JARVIS`
  `hugginggpt/server/configs/config.default.yaml` (`tprompt.parse_task`,
  `response_results`), rewritten for our tools; the parallel execution comes
  from AbuZar-Ansarii/Jarvis' "Multi-Task Decoupler". Standard library only —
  no new dependencies.
- **`main.py --plan "<request>"`** — opt-in CLI entry (17 added lines, no
  existing behaviour touched). On a failed plan it says so and answers through
  the normal path instead of pretending a plan ran.
- **Security unchanged.** Every step goes through `ToolRouter.dispatch()`, so
  permissions, approval, audit and the Emergency Stop apply exactly as for a
  single command. `security/{redaction,approval,emergency,paths}.py` — the
  Batch-1 hold files — were **not modified** (verified: `git diff` shows only
  `main.py`).

### Test evidence (actual commands, this machine)

```
$ ./.venv/bin/python -m pytest tests/test_planner.py -q
50 passed in 0.97s

$ ./.venv/bin/python -m pytest -q
116 passed in 7.00s          # 66 pre-existing + 50 new, zero regressions

$ ./.venv/bin/python tests/hud_http_suite.py
=== RESULT: 84 passed, 0 failed ===
```

### Real end-to-end runs against the actual 1B model (not a mock)

```
$ ./.venv/bin/python main.py --plan "what time is it right now, and what is the git status of this project?"
PLAN (2 step(s), source=model, ok=yes)
  [0] done     get_time  (tool: get_time)
         -> 05:22 PM EAT
  [1] done     git_status  (tool: git_status)
         -> { "cmd": "git status --short --branch", "returncode": 0,
              "stdout": "## main...origin/main\n M main.py\n?? core/planner.py\n?? tests/test_planner.py\n", ... }
  warning: the written answer did not reflect the tool results, so a machine-generated summary was used instead

[+] get_time -> 05:22 PM EAT
[+] git_status -> ## main...origin/main
 M main.py
?? core/planner.py
?? tests/test_planner.py
```

Both steps really executed and both outputs are real. **Five genuine defects
were found by running the real model and were fixed, not papered over:**

1. **No tool ever ran, yet the answer claimed results.** The 1B model put the
   tool name in `task` and left `tool: null`, so both steps became notes while
   the answer still stated a time and a git status. Fixed: Stage 2 now
   resolves from `task` as well as `tool`.
2. **Stage 4 invented results.** With nothing executed the model was still
   asked to write an answer, and wrote one from thin air. Fixed: the model is
   only asked when the plan covers *every* part of the request *and* every
   step produced a real result; otherwise the answer is generated
   deterministically from real outputs.
3. **Half the plan silently dropped.** The model emitted one JSON array per
   line and `raw_decode` kept only the first, losing the git step entirely.
   Fixed: `extract_json()` now scans and merges every top-level value.
4. **A part of the request was never planned.** Fixed twice over: the
   deterministic clause split is handed to the prompt ("the request has 2
   separate parts"), and any part still unplanned is reported as
   `no step was planned for: …` rather than answered.
5. **The answer contradicted the tool output** — the model called a tree with
   three changed files "clean, with no untracked files". Fixed:
   `_digest()` unwraps escaped `stdout` so the model can actually read it, and
   `_grounded()` discards any answer that does not reflect the results,
   replacing it with a machine-generated summary (visible as the warning
   above).

Three further defects were found by the unit tests and fixed: a token-match
threshold loose enough to map `time_machine` → `get_time` (now a strict
majority), a substring matcher that matched single-character labels
(`t` → `get_time`, now length-guarded), and a security test that passed no
approver and so blocked for 30 s in the approval channel (now uses an explicit
denying approver).

### Mock vs real vs pending

| Claim | Kind |
|---|---|
| 50 planner unit tests | **real code, scripted brain** — the model is faked so tests are deterministic and fast |
| 116 full-suite tests | **real** (66 pre-existing, untouched) |
| 84 HUD HTTP tests | **real server, real API, real approval round-trip** |
| 5 `--plan` end-to-end runs | **real GGUF model, real tools, real file system** |
| Parallel execution | **real** — proven with `threading.Barrier`, serialised runs would fail the test |
| Security gate under planning | **real** — a denied dangerous tool is proven not to execute and to be audited |
| Windows `.exe`, mic/speaker/wake word, double-click UX | **PENDING** — WSL2 workspace, never claimed as passed |

### Honest gaps for this batch (PENDING)

- **Windows-only tests remain unrun**: microphone, speaker, wake word,
  screen/OCR, double-click UX, browser auto-open, and the `.exe` build/run.
  This workspace is WSL2; `JAVES_NO_BROWSER=1` still suppresses auto-open.
- **The planner is not yet wired into the HUD/voice/Telegram paths** — it is
  reachable only through `main.py --plan`. Wiring it into `App.handle()` is a
  deliberate next step so it can be reviewed on its own first.
- **The grounding check is conservative, not a proof.** It discards answers
  that do not mention the results, which costs a plainer answer when the model
  summarises well in different words. It cannot detect every possible wrong
  claim — the raw tool output is always shown verbatim in the plan report
  above the answer for exactly that reason.
- **Model-dependent quality.** Which steps get planned, and how well the
  answer reads, depends on the local 1B model; the five fixes above were
  driven by what this specific model actually emitted.
- **`docs/UPSTREAM_STUDY.md` records ideas not yet built** (leon skill
  manifests, layered memory, OpenJarvis scheduled-task service + `doctor`,
  always-on voice, centralised `STRINGS` table). None of them are claimed as
  implemented.

## Next action

Stage 4 — universal model manager and main-brain milestones: exact-filename
Hugging Face import with size/disk checks, GGUF registration/role assignment,
real compatibility inspector and model switching with context preservation.
Keep the Stage 3 security gate in place for every new tool.

---

# Batch: single-file Windows application (`Javes.exe`)

## Goal

One app that starts from one `.exe` on Windows 10/11, with no Python, no WSL2
and no batch launcher required.

## What was built

| File | Lines | sha256 (first 16) | Purpose |
|---|---|---|---|
| `core/approot.py` | 65 | `75cb4d18604d7151` | **new** — freeze-aware `bundle_root()` / `data_root()` |
| `javes_app.py` | 56 | `6a3d7bc8cad630e9` | **new** — exe entry point (double-click → HUD) |
| `javes.spec` | 79 | `e8c43e3d6a35c812` | **new** — PyInstaller one-file spec |
| `core/config.py` | 78 | `829b3d4349ab88c2` | config path now `data_root()`, first-run seeding |
| `main.py` | 542 | `d29dcb20e67a96ea` | `ROOT` now `data_root()` |
| `hud.py` | 744 | `dfe5c6b354da7c05` | extracted `main(argv)`, optional browser open |
| `.gitignore` | 24 | `e9f7a0680a17b211` | ignores `.venv_win/`, `build/`, `dist/`, `*.exe` |

### The design problem this solves

`ROOT = Path(__file__).parent` inside a one-file PyInstaller bundle resolves
to PyInstaller's **temporary extraction folder**, which is deleted on exit.
Settings written there, and `models/` looked up there, would silently vanish
every run. `core/approot.py` splits the two locations:

- `bundle_root()` → read-only code/assets packed into the exe
- `data_root()` → the folder holding `Javes.exe`: `config.json`, `logs/`,
  `models/` persist across runs

From source both return the project folder, so **development and test behaviour
is byte-identical** to before — proven by the unchanged 116 + 84 suites.

### Entry point routing (`javes_app.py`)

| Invocation | Result |
|---|---|
| `Javes.exe` (double-click, no args) | HUD + opens browser |
| `Javes.exe --hud [--host H] [--port P]` | HUD + opens browser |
| `Javes.exe --check` / `--plan` / `--say` / … | normal `main.py` CLI |

`python main.py` still drops into the normal text chat — dev behaviour
unchanged.

## Build command

```
.venv_win\Scripts\pyinstaller.exe javes.spec --noconfirm --clean --distpath .
```

Windows CPython 3.12.14 + PyInstaller 6.22.3 + `llama-cpp-python` 0.3.19
(offline, from the pre-downloaded `wheels/`). Result: **`Javes.exe`, 23,738,150
bytes**, sitting next to `config.json` and `models/`.

First build failed with
`[WinError 3] ... _MEI000022442\llama_cpp\lib` because `llama_cpp` only
loads its ggml/llama DLLs from its own `lib/` folder with ctypes at runtime;
`hiddenimports=["llama_cpp"]` alone does not collect them. Fixed by adding
`LLAMA_BINARIES` to the spec. Verified: `Brain model loaded: True`.

## Tests run

| Command | Result |
|---|---|
| `./.venv/bin/python -m pytest -q` | **116 passed** in 11.19s |
| `./.venv/bin/python tests/hud_http_suite.py` | **84 passed, 0 failed** |
| `./Javes.exe --check` | **real, on Windows 11** — `OS: Windows 11`, `Brain model loaded: True`, `Tools registered: 42`, `Long-term memories: 4`, `Audit integrity: ok (212 records)`, RC=0 |
| `./Javes.exe --say "In one short sentence, what is Javes?"` | **real** — answered in 21.7 s |
| `./Javes.exe --say "what time is it right now?"` | **real tool** — `01:43 PM E. Africa Standard Time` |
| `./Javes.exe --plan "what time is it … git status …"` | **real** — 2 steps, both executed, real `git status` output, RC=0 |
| `./Javes.exe --hud --port 8766` → `Invoke-WebRequest` | **real** — HTTP 200, 29,904 bytes, `<title>Javes</title>` |
| `./Javes.exe` (no args) → `Invoke-WebRequest :8765` | **real** — HTTP 200, 29,904 bytes, `<title>Javes</title>` (double-click path) |
| `GET /api/status` | **real** — `{"model_loaded": true, "tools": 42, "memories": 4, "pending_approvals": 0, "emergency": {...}, "audit_integrity": true}` |

## Test honesty — two failures were mine, not the app's

1. **First HUD attempt returned HTTP 000.** Cause: I slept 12 s while model
   load alone takes ~21 s, then ran `pkill -f "Javes.exe"`, which matched my
   **own shell** and SIGTERM'd it.
2. **Second attempt: three instances running, two stuck zombies** holding the
   port, accepting connections and closing them with no response. Fixed by
   killing by **exact Windows PID** (`taskkill /PID n /F`), never by pattern.
3. **Third attempt: HTTP 000 from WSL while Windows returned 200.** Cause:
   **WSL2 loopback ≠ Windows loopback.** `curl` from WSL gave
   `connect to 127.0.0.1 port 8766 … Connection refused` while the socket was
   demonstrably `LISTENING` on `127.0.0.1:8766`. Re-tested from the Windows
   side with `Invoke-WebRequest` / `curl.exe` — 200 both times.

**Nothing in the application was changed to make these pass.** All three were
test-harness errors, and the app is only claimed as working where Windows
itself confirmed it.

### Mock vs real vs pending

| Claim | Kind |
|---|---|
| 116 full-suite + 84 HTTP tests | **real** |
| `.exe` runs, detects Windows 11, 42 tools, audit ok | **real — executed on Windows 11** |
| Brain answers + planner + tools via `.exe` | **real — real GGUF model, real tools** |
| HUD serves 200 on both entry paths | **real — from the Windows side** |
| Browser auto-open on double-click | **PENDING** — suppressed with `JAVES_NO_BROWSER=1` so no window was forced open during testing |
| Microphone, speaker, wake word, screen/OCR, GPU | **PENDING** — no hardware in this workspace; `--check` honestly reports `no` for all of them |
| Antivirus heuristics, low-end (8 GB) start-up time | **PENDING** — not measured |

## Honest gaps for this batch

- `Audio/Display/OCR/FFmpeg/GPU` report `no` because those optional packages
  are **not bundled**. All of them are imported lazily inside functions, so
  the features degrade to "unavailable" instead of crashing — but they are
  genuinely unavailable in this exe, not merely undetected.
- One-file extraction means start-up cost on every launch; measured only on
  this machine (≈21 s including model load), **not** on the 8 GB low-end target.
- The bundled `config.json` is a default seed. Moving `Javes.exe` to an empty
  folder gives a working HUD and CLI but **no model** — `models/` must travel
  with it. Not yet surfaced in the UI.

## Batch 5 — full local file-system + terminal access

Seven files (4 new, 3 modified). `security/{redaction,approval,emergency,paths}.py`
still untouched — **`git status --porcelain security/` is empty**.

### Files

| Path | Lines | SHA256 |
|---|---:|---|
| `tools/workspace.py` **(new)** | 151 | `f29da4bf6050b6c6b4f89c830e5643e6eb5a49792d0ef891abc662d699a4178a` |
| `tools/system_access.py` **(new)** | 541 | `ad7e58d66d8858b70ff10fde3a3d3ab6075564303852a81b6db6ec7b5aec7614` |
| `tests/test_system_access.py` **(new)** | 296 | `cd3890df7281d0afb3b3e4a36ca99ac518fdfb66dec624cf9a9aba12cf9264c4` |
| `scripts/real_fs_test.py` **(new)** | 247 | `c103498ba092dec6bee02387720841dfc1bdfb9eeca0966f85fcdbc563136812` |
| `tools/basic.py` | 401 | `29aacb14f16d69895c9ca9803ce81ab410ce587b3a22a6e98ae399afa8953d76` |
| `main.py` | 574 | `2e3a687ebcc44f7ee2f043f2dfbbe2aca698bb143eb5c2bc69e5f9d23b10973f` |
| `config.json` | 98 | `082dc3a14f902ad6203c0bf2fc2ca8dcea9c6e2b6a21b1107049ee10ced938b1` |

### What was built

- **`tools/workspace.py`** — multi-root workspace. `set_primary()` *replaces*
  the root list (so the single-root sandbox tests stay honest), `resolve()`
  validates every path with `security.paths.is_within` plus a realpath check
  that rejects a symlink pointing outside. Also holds the shared
  `os_error()` mapper so all file tools word ENOENT/EACCES/ENOTDIR identically.
- **`tools/system_access.py`** — 11 new tools: `create_folder`, `edit_file`,
  `rename_path`, `move_path`, `copy_path`, `delete_dir`, `search_files`,
  `open_path`, `allow_root`, `run_shell`, `run_dangerous_shell`.
- **`run_shell`** picks `cmd.exe /d /s /c`, `powershell.exe -NoProfile
  -NonInteractive -ExecutionPolicy Bypass -Command`, or `bash -c`, runs in a
  workspace-validated cwd, and returns **stdout and stderr as separate
  streams** with `returncode`, `duration_s`, `timed_out` and line counts.
  `stream_shell()` is the same path with an `on_line` callback for live output.
- **`tools/basic.py`** — `read_file`/`write_file`/`list_dir`/`delete_file`
  now work across every allowed root instead of only the project folder;
  `set_sandbox_root()` still means "exactly one root".
- **`main.py`** — `_workspace_roots()` adds the user's home by default
  (`fs.allow_home: true`, overridable) plus any folder in `fs.roots`.
- **`config.json`** — new `"fs": {"allow_home": true, "roots": []}` block.

### Safety, and where it deliberately stops

Nothing was weakened. Every path still goes through `security.paths.is_within`;
`delete_dir`/`move_path`/`rename_path`/`allow_root`/`run_dangerous_shell` are
`Risk.DANGEROUS` so the existing approval flow asks a human first;
`PermissionPolicy.classify` escalates `run_shell` by content for free
(`rm -rf`, `dd if=`, `sudo`, `shutdown`, `format`, `mkfs`, `curl|sh`,
`kill -9`, `pip/npm install`, and any `;&|\`$()` metacharacter).

**One real gap found and reported rather than papered over:**
`security/permissions.py` has no `del` keyword in `DANGEROUS_KEYWORDS`, and its
`SYSTEM_PATHS` check only inspects `args["path"]` — not `args["command"]`. So
`del /s /q C:\Windows` would **not** escalate. That file is held for review, so
it was not edited. Instead `system_access._guard_destructive()` refuses
Windows-only destruction (`del`, `erase`, `rd`, `rmdir`, `Remove-Item`,
`Stop-Computer`, `Restart-Computer`, `diskpart`, `reg delete`) inside
`run_shell` and points at `run_dangerous_shell`, which is `Risk.DANGEROUS` and
therefore always confirms. Closing this properly needs a one-line
`"del"` addition to the held keyword set once review finishes.

### Bugs found by the real test and fixed (not worked around)

1. `IsADirectoryError` is an `OSError` subclass, so the guard inside
   `copy_path` was caught by its own `except OSError` and re-wrapped into a
   useless raw `OSError`. Moved the check out of the `try`.
2. `move_path`/`copy_path` into a not-yet-existing folder raised
   `FileNotFoundError` instead of creating the destination parent.
3. `read_file` leaked a raw `FileNotFoundError: [Errno 2] ...` while
   `system_access` produced a friendly message — the two code paths disagreed.
   Unified on `workspace.os_error()`.
4. `scripts/real_fs_test.py` cleanup could not delete its own test folder
   because the folder was registered as a workspace root. The product was
   right (refusing to delete a root); the test now asserts that refusal *first*,
   then drops the root and deletes for real.

### Exact commands and results

```
$ ./.venv/bin/python -m pytest -q
  144 passed, 3 skipped in 17.03s          (was 116; +28 new)

$ ./.venv/bin/python -m pytest tests/test_security.py -q
  36 passed in 0.92s

$ ./.venv/bin/python tests/hud_http_suite.py
  === RESULT: 84 passed, 0 failed ===

$ ./.venv/bin/python scripts/real_fs_test.py     # run twice, both times:
  RESULT: 28/28 checks passed
  every check genuinely passed                 EXIT=0
```

The 3 skips are Windows-only by construction: `cmd`, `powershell`, `del`.

### Mock vs real vs pending-Windows

| Claim | Kind |
|---|---|
| 144 unit + 36 security + 84 HTTP tests | **real** |
| folder created, file written/read/edited on disk | **real — actual bytes, read back** |
| search returned `['work/notes.txt']`, rename/move/copy on disk | **real** |
| `run_shell` → `/usr/bin/bash`, `platform-ok` + real cwd, `rc=7` → `stdout='real-stdout'` / `stderr='real-stderr'` | **real — separate streams, real exit code** |
| ENOENT / permission / empty-command / outside-workspace refusals | **real** |
| confirmation prompts really fired (`delete_dir (dangerous)`) | **real — approval engine, not simulated** |
| `cmd` / `powershell` shells, `del` guard, file ops on Windows paths, `run_dangerous_shell` | **PENDING — Windows**, 3 tests skipped on Linux; needs `Javes.exe` rebuild |
| `open_path` launching a real GUI app | **PENDING — Windows** (no `xdg-open` in this workspace) |
| live `stream_shell` output in the HUD | **not wired to the UI yet** — the callback exists and is tested, no SSE endpoint consumes it |

## Honest gaps for this batch

- `fs.allow_home: true` means the assistant can reach the whole user profile
  by default. That is what "full access to my files" asked for, and system
  folders still escalate to confirmation — but it is a real widening of the
  old project-folder-only sandbox and should be reviewed as such.
- `run_shell` returns output when the command *finishes*; only `stream_shell`
  (unwired) is genuinely live.
- The exe is stale: it still registers 42 tools and has none of this batch.

## Next action

Rebuild `Javes.exe` and run the Windows-side tests (`cmd`, `powershell`, the
`del` guard, real Windows paths), then route the five-project routing study
into the app, then rebuild the HUD from the UI study.
