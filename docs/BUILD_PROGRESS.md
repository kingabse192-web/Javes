# Javes Build Progress

**Last updated:** Stage 3 security foundation — implemented, tested and verified.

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

## Next action

Stage 4 — universal model manager and main-brain milestones: exact-filename
Hugging Face import with size/disk checks, GGUF registration/role assignment,
real compatibility inspector and model switching with context preservation.
Keep the Stage 3 security gate in place for every new tool.
