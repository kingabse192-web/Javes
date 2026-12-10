# Javes

A local, private JARVIS-style assistant. Javes runs a GGUF language model on
your own machine, talks to your tools through a permission-gated router, keeps
memory in local SQLite files, and never sends your data to a cloud service
unless a tool you explicitly enabled does so.

The pipeline is:

```
Wake word -> Whisper STT -> GGUF brain -> Tool router -> Permission check
          -> Tool execution -> Piper TTS -> Speaker
```

Javes also runs fully in text mode and in a local web HUD, which is useful on a
headless machine or WSL.

---

## What is included

| Area | Capability |
|---|---|
| Brain | Local GGUF models via `llama-cpp-python`; automatic best-fit model selection; offline rule-based fallback |
| Voice | openWakeWord wake word, faster-whisper STT, Piper TTS, spoken yes/no approvals |
| Memory | Short-term conversation context plus local SQLite long-term memory with semantic-ish recall |
| Tools | Time, weather, web search/research, apps, terminal, files, screenshots/OCR, media, git, tests, logs, CRM, calendar, email, ads |
| Computer control | Mouse/keyboard/screen via `pyautogui` + `mss` (requires a desktop session) |
| Vision | Optional local multimodal GGUF (LLaVA/Moondream-style) with OCR fallback |
| Automation | Read-only git tools, pytest runner, TODO scanner, service health, sub-agent fan-out |
| Personal logistics | IMAP/SMTP email, local ICS calendar, SQLite CRM, dry-run/live-paused Meta ads |
| Remote | Telegram bot with inline Approve/Deny buttons |
| Safety | Three-level risk policy, sandboxed file paths, dangerous-action escalation, append-only audit log |
| UI | Dependency-free local web HUD with live status, tools, audit trail, and browser permission prompts |

Every action is written to `logs/audit.sqlite3`.

---

## Requirements

- Python 3.10–3.12 (3.12 is what the project is developed and tested on)
- 8 GB RAM recommended; the default 1B Q4 model runs in about 2 GB
- Optional: an NVIDIA GPU with 6–8 GB VRAM (`brain.gpu_layers` > 0)
- For voice: a microphone and speaker
- For desktop control: a real desktop session (not WSL/SSH)
- System packages (Linux): `ffmpeg`, `portaudio19-dev`, `tesseract-ocr`
- Windows: install FFmpeg and Tesseract and make sure they are on `PATH`

The project's virtual environment is `.venv/`; nothing is installed globally.

---

## Quick start

### Linux / macOS / WSL

```bash
cd Javes
./setup.sh
./.venv/bin/python main.py
```

`setup.sh` creates `.venv`, installs `requirements.txt`, and downloads the
default GGUF brain, Piper voice, and wake-word model. If `uv` is installed it
uses it; otherwise it falls back to `python -m venv` + `pip`.

### Windows

Double-click `install.bat` (fast prebuilt `llama-cpp-python` wheel), or run:

```bat
setup.bat
run.bat
```

### Windows one-click (recommended)

Double-click `Start-Javes.bat`. It is a single script that checks what Javes
needs, installs only what is missing, then starts the HUD:

- verifies WSL2 + the `Ubuntu` distro, and prints the exact
  `wsl --install -d Ubuntu` command if they are absent
- finds the project folder itself (`%~dp0` + `wslpath`), so it works from any
  path or user name
- checks the system packages (`git`, `curl`, `ffmpeg`, `tesseract-ocr`,
  `portaudio19-dev`) and installs the missing ones with `sudo apt-get`
- creates `.venv` with Python 3.12 via `uv` when it is missing or too old
  (Javes needs Python 3.10–3.12)
- installs `requirements.txt` (only what is absent) and gets
  `llama-cpp-python` from the prebuilt CPU wheel, rebuilding from source only
  if that fails
- checks the GGUF brain (`models/llm/*.gguf`) and downloads it if absent
- starts `hud.py` on `http://127.0.0.1:8765` and opens your browser

It is safe to re-run and prints an `[ok]` / `[MISSING]` line for every item.
To see what is missing without installing anything:

```bat
Start-Javes.bat --check
```

Add `--voice` to also fetch the Piper voice and wake-word models. The same
logic lives in `javes_bootstrap.sh`, which can be run by hand inside WSL.

### Manual install

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python scripts/download_models.py
```

If PyPI is slow, set an index/mirror:

```bash
JAVES_PIP_INDEX=https://pypi.org/simple ./setup.sh
```

For `llama-cpp-python`, the prebuilt CPU wheel is strongly recommended:

```bash
./.venv/bin/python -m pip install --only-binary=:all: \
  --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
  llama-cpp-python
```

Building from source needs CMake, a C++ compiler, and several minutes.

---

## Running

```bash
./.venv/bin/python main.py              # text chat (works everywhere)
./.venv/bin/python main.py --check      # capability + model report
./.venv/bin/python main.py --models     # list local GGUF models, ranked by fit
./.venv/bin/python main.py --say "what time is it?"
./.venv/bin/python main.py --voice      # full voice loop (mic + speaker)
./.venv/bin/python main.py --telegram   # Telegram remote control
./.venv/bin/python hud.py               # web HUD on http://127.0.0.1:8765
```

Useful flags:

```text
--model NAME      force a model (name fragment or path)
--yes             auto-approve permission prompts (for scripted runs; still audited)
--host/--port     HUD bind address (default 127.0.0.1:8765)
```

Conversation mode is a REPL. Type `quit`, `exit`, or `:q` to leave.

### Web HUD

```bash
./.venv/bin/python hud.py
```

Open <http://127.0.0.1:8765>. When a tool needs approval, a card appears in the
console with **Approve** / **Deny** buttons. If nobody answers within 120
seconds the request is denied. The HUD binds to localhost by default; do not
expose it to a network without adding authentication.

### Telegram

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy the token.
2. Put it in `config.json` under `telegram.token` (or set
   `JAVES_TELEGRAM_TOKEN`).
3. Put your numeric Telegram user ID(s) in `telegram.allowed_user_ids`.
4. Run `./.venv/bin/python main.py --telegram`.

The bot refuses all other user IDs when the allowlist is non-empty. Dangerous
actions send an inline **Approve** / **Deny** keyboard to your chat.

### Voice

```bash
./.venv/bin/python main.py --voice
```

The loop listens for the wake word, records until silence, transcribes, runs the
turn, and speaks the reply. Dangerous actions are confirmed out loud.

The downloader installs openWakeWord's bundled **"hey jarvis"** model, which is
the closest pre-trained match for Javes. To use a custom phrase, train an
openWakeWord model and point `voice.wakeword_model` at the `.onnx` file.
Whisper downloads its model automatically on first use.

---

## Models

Models live in `models/`:

```
models/llm/       *.gguf language models (and optional vision models)
models/piper/     Piper voice .onnx + .onnx.json
models/whisper/   faster-whisper cache (optional)
models/wakeword/  openWakeWord .onnx
```

`scripts/download_models.py` fetches:

- `Llama-3.2-1B-Instruct-Q4_K_M.gguf` (~770 MB) — the default brain
- Piper `en_US-amy-medium` (~63 MB)
- openWakeWord `hey_jarvis_v0.1.onnx`

```bash
./.venv/bin/python scripts/download_models.py            # all
./.venv/bin/python scripts/download_models.py --brain    # brain only
./.venv/bin/python scripts/download_models.py --piper    # voice only
./.venv/bin/python scripts/download_models.py --wakeword # wake word only
```

Downloads resume automatically. If Hugging Face is blocked, set
`JAVES_HF_ENDPOINT` to a mirror (for example `https://hf-mirror.com`) or copy a
GGUF file into `models/llm/` manually.

Javes also scans extra model directories from `brain.extra_model_dirs` and
auto-selects the best model that fits the RAM budget. You can list them with
`python main.py --models` and force one with `--model`.

### Optional vision model

Set `vision.model_path` and `vision.mmproj_path` in `config.json` to a
multimodal GGUF and its projector. `describe_screen` will use it to explain the
screen; otherwise it falls back to OCR.

---

## Configuration

`config.json` is read at startup. Environment overrides:

| Variable | Config key |
|---|---|
| `JAVES_MODEL_PATH` | `brain.model_path` |
| `JAVES_TELEGRAM_TOKEN` | `telegram.token` |
| `JAVES_EMAIL_PASSWORD` | `email.password` |
| `JAVES_META_TOKEN` | `ads.meta_access_token` |
| `JAVES_HF_ENDPOINT` | downloader mirror |

Key sections:

- `brain` — model path/dirs, context size, max tokens, temperature, GPU layers,
  threads, grammar, max ReAct steps.
- `voice` — Whisper model/compute type, Piper voice, wake-word model/threshold,
  sample rate, silence window, max recording length, voice approvals.
- `memory` — short-term turn count, SQLite path.
- `security` — confirmation requirement, audit DB, sandbox root, allow/deny
  path lists.
- `telegram` — token and allowed user IDs.
- `email` / `calendar` / `crm` / `ads` — optional integrations, disabled or
  dry-run by default.
- `vision` — optional multimodal model paths.

Do not commit real tokens or passwords. `logs/` and model files are ignored by
git.

---

## Safety and permissions

Every tool declares a risk level:

- **safe** — time, weather, web search, read a sandboxed file, screenshot
- **medium** — write a file, run a terminal command, send a Telegram message,
  create a calendar event, run tests
- **dangerous** — send email, delete a file, spend money, deploy, change system
  settings

The policy can escalate a medium tool to dangerous based on its arguments:
`sudo`, `rm -rf`, `mkfs`, `dd`, `shutdown`, `systemctl stop`, `curl | sh`,
force-push, writes under `/etc` and similar paths, and the dangerous keyword
list in `security/permissions.py`.

Behavior:

- safe tools run immediately;
- medium and dangerous tools ask for approval (text prompt, HUD card, spoken
  yes/no, or Telegram buttons);
- denied actions are recorded and never executed;
- every decision and execution is appended to `logs/audit.sqlite3`;
- file tools resolve paths inside the sandbox root and reject escapes;
- `delete_file` refuses directories and any path outside the sandbox;
- ads are dry-run by default; a live Meta campaign is created **PAUSED** and
  never given a budget by Javes.

`--yes` exists for unattended/scripted demos and auto-approves everything. It
still writes the full audit trail. Do not use it on a machine you do not trust
the caller to control.

---

## Security foundation (Stage 3 hardening)

The security layer is deterministic and independent of the language model. The
LLM can only *request* actions; it never authorises itself.

| Module | Responsibility |
|---|---|
| `security/permissions.py` | Immutable risk policy; SAFE auto-allow, MEDIUM/DANGEROUS always confirm; token-based danger escalation; structured command checks; exact app allowlist; symlink-aware path checks |
| `security/approval.py` | Strict approvals: random 192-bit request IDs, canonical argument hashing, process-bound credentials, explicit decisions only (no `bool()` coercion), race-safe first-decision-wins, deadlines and bounded queues |
| `security/emergency.py` | One process-wide Emergency Stop: blocks tool execution, cancels pending approvals, terminates active shell processes, stops audio and computer-control loops; reset requires the process secret **and** the exact phrase `RESET EMERGENCY STOP` |
| `security/audit.py` | Redacted, append-only, hash-chained SQLite log with cross-process locking, rotation, bounded reads and fail-closed writes |
| `security/redaction.py` | Precise secret detection (PEM/JWT/provider tokens/auth headers/Luhn-checked cards) with nested-value support; avoids false positives such as `monkey` or `keyboard` |
| `security/paths.py` | `O_NOFOLLOW` + directory-FD file operations on POSIX; realpath/reparse checks on Windows |

Consequences you will notice:

- Unknown tools are **default-denied** and the denial is audited.
- Duplicate tool registration raises an error instead of silently replacing a
  handler; specs returned to the model are detached copies.
- Tool arguments are validated against each function signature before execution.
- Authorisation and execution are **separate** audit records; a failed tool is
  recorded with `ok=0`. If an audit write fails, the action does not run.
- `--yes` is now an explicit **unattended mode** flag (fully audited); it is no
  longer a silent config bypass. Medium-risk actions can only be auto-allowed
  by an explicit tool-name allowlist.
- The HUD has an **EMERGENCY STOP** button and an authenticated reset panel.
  Approvals and stop/reset endpoints require a per-session CSRF token.
- `python main.py --check` reports Emergency Stop state and audit-chain integrity.
- `python main.py --emergency-stop` activates the stop; `--emergency-reset
  --reset-token TOKEN` performs an interactive, authenticated reset (the token
  belongs to the running process; a caller cannot reset with a boolean).

Windows note: CPython does not expose `dir_fd`/`O_NOFOLLOW` on Windows, so file
sandboxing there uses strict realpath plus reparse-point checks. POSIX gets the
stronger race-resistant open. This difference is intentional and documented,
not a claim of identical behaviour.

## Project layout

```
Javes/
├── main.py                 entrypoint, ReAct loop, reflex wiring
├── hud.py                  local web HUD + approval broker
├── config.json             runtime settings
├── core/
│   ├── brain.py            GGUF model loading, prompting, tool-call parsing
│   ├── memory.py           short-term + SQLite long-term memory
│   ├── models.py           GGUF discovery, RAM-fit ranking
│   ├── reflex.py           deterministic command handling
│   ├── tool_router.py      tool dispatch + permission gate
│   ├── voice_loop.py       wake word, STT, TTS, spoken approvals
│   ├── vision.py           optional multimodal GGUF adapter
│   └── platform_detect.py  audio/display/OCR/GPU capability checks
├── tools/
│   ├── basic.py            time, weather, web, apps, files, terminal
│   ├── computer_control.py mouse/keyboard
│   ├── screen_vision.py    screenshots, OCR, vision fallback
│   ├── media.py            YouTube search/play
│   ├── dev_tools.py        git, pytest, logs, TODO scan, fan-out
│   ├── personal.py         email, calendar, CRM, ads
│   └── remote.py           Telegram bot + approvals
├── security/
│   ├── permissions.py      immutable risk policy and permission gate
│   ├── approval.py         strict, authenticated approval manager
│   ├── emergency.py        global Emergency Stop controller
│   ├── audit.py            redacted, hash-chained audit log
│   ├── redaction.py        secret detection / redaction
│   └── paths.py            traversal- and symlink-resistant file operations
├── docs/BUILD_PROGRESS.md  stage status and honest environment limitations
├── scripts/download_models.py
├── tests/                  core, tools and security regression suites
└── logs/                   audit, memory, CRM, calendar, screenshots
```

---

## Tests

```bash
./.venv/bin/python -m pytest -q
# or, without pytest:
./.venv/bin/python tests/test_core.py
```

The suite (61 tests) covers permissions/escalation, audit decisions and hash
chain, sandbox escapes and symlinks, secret redaction at rest, rotation,
approval manager authentication/races/timeouts, Emergency Stop activation and
reset, tool-router validation/isolation, memory recall, tool-call parsing,
reflex commands, calendar validity, sub-agent merging, and HUD approval
round-trips. It does not need a model, microphone, or desktop.

---

## Troubleshooting

**"Brain model loaded: False" / offline brain**
Run `python main.py --models`; if no model fits, download the default Q4 model
or free RAM. `llama-cpp-python` must import successfully:
`python -c "import llama_cpp"`. On Windows use the prebuilt wheel in
`install.bat`.

If importing fails with `libc.musl-x86_64.so.1`, the prebuilt Linux wheel is an
Alpine/musl build and cannot load on glibc. Rebuild it from source (CMake and a
C++ compiler required):

```bash
CMAKE_ARGS="-DGGML_NATIVE=OFF -DLLAMA_CURL=OFF" \
  ./.venv/bin/python -m pip install --no-build-isolation --force-reinstall llama-cpp-python
# or, if this venv uses uv:
CMAKE_ARGS="-DGGML_NATIVE=OFF -DLLAMA_CURL=OFF" \
  uv pip install --python .venv/bin/python --no-build-isolation --reinstall llama-cpp-python
```

**HUD approval card never appears**
The request may have already timed out (default 120 s) or been auto-approved
with `--yes`. Check `/api/status` and the audit log.

**Voice loop says no audio device**
WSL/SSH usually has no audio. Run Javes on the Windows/Linux desktop, or use
text/HUD mode.

**Desktop control unavailable**
There is no `DISPLAY`/`WAYLAND_DISPLAY`, or you are on WSL. Computer control
requires a real desktop session; run `python main.py --check` to confirm.

**OCR unavailable**
Install Tesseract (`sudo apt install tesseract-ocr` on Debian/Ubuntu) and the
Python `pytesseract` package. The screen tools degrade gracefully without it.

**Downloads are very slow**
Resume with `python scripts/download_models.py`; it keeps a `.part` file. Use
`JAVES_HF_ENDPOINT` for a mirror, or download the GGUF in a browser and put it
in `models/llm/`.

**Piper errors**
Piper 1.x returns audio chunks; Piper 0.x writes a wave file. `voice_loop.speak`
supports both. Ensure the `.onnx` file is complete (about 63 MB for Amy medium)
and the matching `.onnx.json` sits next to it.

**Telegram says not configured**
Install `python-telegram-bot`, set `telegram.token`, and set at least one
allowed user ID before starting the bot.
