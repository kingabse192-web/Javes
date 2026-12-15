# Upstream study — five JARVIS-like projects

What JAVES can learn from five open-source JARVIS-style assistants, what we
deliberately do **not** take, and where each idea landed.

## How this was studied

All five repositories were cloned, read on disk, and inspected file by file.
The clones live **outside** this repository (on the Linux side of the
workspace, at `~/jarvis_reference/`) so that no third-party source ever enters
this project or its GitHub history.

Studied: 2026-12-15.

**Nothing was copied.** Every idea below was re-implemented from scratch in
Python for JAVES; the wording of upstream prompts was rewritten for JAVES'
own tool set rather than reused. Where a prompt is *derived* from upstream it
is noted explicitly.

## Licences

| Project | Repository | Licence |
| --- | --- | --- |
| microsoft/JARVIS (HuggingGPT) | `github.com/microsoft/JARVIS` | MIT — Copyright (c) Microsoft Corporation |
| OpenJarvis | `github.com/open-jarvis/OpenJarvis` | Apache License 2.0 |
| leon | `github.com/leon-ai/leon` | MIT — Copyright (c) 2019-present, Louis Grenard |
| Jarvis (AbuZar Ansarii) | `github.com/AbuZar-Ansarii/Jarvis` | MIT — Copyright (c) 2026 AbuZar Ansarii |
| Jarvis Desktop Voice Assistant | `github.com/kishanrajput23/Jarvis-Desktop-Voice-Assistant` | MIT — Copyright (c) 2021 Kishan Kumar Rai |

JAVES itself carries no upstream code, so no upstream licence is inherited.
MIT and Apache-2.0 both permit independent re-implementation; attribution is
given here for every idea that was taken.

---

## 1. microsoft/JARVIS (HuggingGPT) — MIT

The reference implementation of the **four-stage LLM pipeline**, which is the
backbone of `core/planner.py`.

**What we read**

- `hugginggpt/server/configs/config.default.yaml` — the stage prompts:
  `tprompt.parse_task` (decompose into tasks and *"the dependencies between
  tasks"*), `tprompt.choose_model` (select a model per task), and
  `tprompt.response_results` (write the final answer from results), each with
  few-shot demos under `demos/demo_*.json`.

**What we take**

- The **four-stage shape**: Task Planning → Tool Selection → Task Execution →
  Response Generation, implemented as `decompose()` → `select_tool()` →
  `execute()` → `synthesize()` in `core/planner.py`.
- `dep` / dependency handling between steps, and the notion of passing a
  previous step's output into a later one (HuggingGPT's `<GENERATED>-dep_id`
  becomes our `<GENERATED>-<id>` substitution in `_resolve_args`).
- Few-shot prompting: the prompt *shows* the JSON shape instead of describing
  it, because the local brain is a 1B model.

**What we reject**

- `choose_model` / HuggingFace model selection entirely — JAVES picks from its
  own42 registered tools, not from HF pipelines.
- The HF ecosystem, the server component, and the deployment layer.
- The upstream prompt wording itself (rewritten for JAVES tools).

**Status:** implemented and tested (`core/planner.py`, `tests/test_planner.py`,
CLI flag `main.py --plan`).

> Note: this repository is effectively unmaintained (last activity mid-2025,
> thousands of open issues). It is a *design* reference, not a dependency.

---

## 2. OpenJarvis — Apache-2.0

The most Windows-aware of the five, and the model for JAVES' upcoming Windows
service work.

**What we read**

- `deploy/windows/install.ps1` and `deploy/windows/jarvis-service.ps1` —
  per-user Windows installation and a scheduled-task service loop.
- `deploy/windows/README.md`, `README.md:51` — `jarvis doctor` reports install
  and download status.

**What we take (next batches)**

- A **per-user scheduled task** that keeps JAVES running on Windows without
  requiring administrator rights — matching the `.exe` packaging batch.
- The **`doctor` idea**: a single command that reports what is installed,
  what works and what is missing. JAVES already has the seed of this in
  `main.py --check` (capability report); OpenJarvis confirms the pattern is
  worth having.
- Windows-first install experience: one script, no manual steps.

**What we reject**

- Its Tauri/Rust desktop shell and Rust extension downloads — JAVES ships a
  Python HUD plus a PyInstaller `.exe`.
- Running a remote API server as the default posture.

**Status:** planned. Not yet implemented; nothing in this batch claims it.

---

## 3. leon — MIT

The best reference for a **skills system** and **layered memory**.

**What we read**

- `skills/agent/<name>/skill.json` + `SKILL.md` — declarative *agent* skills.
- `skills/native/<name>/skill.json` + `src/` + `locales/` — *native* skills
  with explicit actions (e.g. `skills/native/date_time_skill/skill.json`
  declares `name`, `icon_name`, `bridge`, `version`, `description`).
- `skills/` currently holds agent skills `coding`, `document-authoring`,
  `live-tutorial`, `media-production`.
- `core/context/ARCHITECTURE.md` — how runtime, memory, tools, skills and
  clients fit together.
- `README.md:119-120` — native skills follow explicit actions, agent skills
  guide a flexible loop, **both use the same tool system**; memory keeps
  temporary context, persistent facts/preferences, daily summaries and recent
  discussion, **isolated per profile**; tools run in **isolated workers**.

**What we take (next batches)**

- A **`skills/` folder with `skill.json` manifests** that register into
  JAVES' existing `ToolRouter`, so a skill adds tools instead of forking the
  app — the same "two skill types, one tool system" split.
- **Layered memory** (temporary / facts / daily / recent) on top of
  `core/memory.py`, isolated per profile.
- Keeping every skill behind the same router, so the Stage-3 security gate
  applies to skills automatically.

**What we reject**

- The Node/TypeScript runtime, `bridges/`, and the bundled
  llama.cpp/Python/Node toolchain under `bin/`.
- Its web and desktop applications.

**Status:** planned.

---

## 4. Jarvis (AbuZar Ansarii) — MIT — Dart/Flutter

Source of the **parallel multi-task** idea that JAVES already shipped.

**What we read**

- `lib/widgets/brain_dump_dialog.dart` — the "Chaotic Brain Dump" dialog,
  `MultiTaskDecouplerService`, buttons `EXECUTE PARALLEL DECOUPLING` and
  `PARALLEL DISPATCH LEDGER`.
- `lib/screens/home/home_screen.dart:417` — UI section *Multi-Task Decoupler*.
- `lib/screens/settings/jarvis_settings_screen.dart:33,111,359` — *Always-On
  Voice & Speech Synthesis* and the always-on hands-free toggle.
- `lib/screens/home/home_screen.dart:56-57` — wake-word trigger switching the
  app into the HUD.

**What we take**

- **Parallel execution of independent parts of a compound request.** JAVES
  implements this as the per-level `ThreadPoolExecutor` in
  `TaskPlanner.execute()`: steps with no dependency on each other run
  concurrently, steps that depend on them wait, and a failed dependency skips
  its dependants. Proven by a barrier-based test
  (`test_run_independent_steps_really_run_in_parallel`).
- **Always-on voice + wake word** — planned for the voice batch.

**What we reject**

- The Dart/Flutter stack and its UI: Flutter is not our runtime, and two of
  the five projects cannot even run in this environment.
- Its single-purpose dialogs (we keep one HUD).

**Status:** parallel execution implemented and tested; voice planned.

---

## 5. Jarvis Desktop Voice Assistant (Kishan Kumar Rai) — MIT — Python

**What we read**

- `Jarvis/jarvis.py:15-16` — `# BASIC LANGUAGE STRINGS` / `STRINGS = {`, a
  centralised translation dictionary.
- `Jarvis/jarvis.py:99,105` — `speak(STRINGS[lang]['time'], lang)` (the same
  key looked up per language).
- `README.md:35` — *"a centralized translation system (`STRINGS`
  dictionary), making it extremely easy to add new languages"*.

**What we take (planned)**

- A **single centralised string table** for HUD/CLI text so messages can be
  localised without hunting through the code — same pattern, our own table.

**What we reject**

- Its single-file structure and hardcoded command flow. JAVES keeps a tool
  router plus a planner instead of a long `if/elif` command chain, so new
  capabilities do not require editing one giant file.

**Status:** planned.

---

## What we deliberately did not take

- **No third-party source code** in any form — no vendored files, no
  copied prompts, no translated snippets.
- **No new runtime dependencies.** The planner uses only the standard library
  (`json`, `re`, `concurrent.futures`, `dataclasses`).
- **No bypass of the security gate.** Every planned step goes through
  `ToolRouter.dispatch()`, so permissions, approval, audit and the Emergency
  Stop apply exactly as they do for a single command. This was verified by a
  test that asserts a denied dangerous tool never executes
  (`test_security_gate_still_blocks_dangerous_tools`).
- **No unverified claims.** Ideas that could not be confirmed on disk in the
  clones were left out of this document rather than reported as findings.

## Ideas found but not yet adopted

| Idea | Source | Why it is not in yet |
| --- | --- | --- |
| `skill.json` manifests | leon | Next batch — needs its own tests |
| Layered per-profile memory | leon | Next batch — touches existing memory paths |
| Windows scheduled-task service + `doctor` | OpenJarvis | Same batch as the `.exe` |
| Always-on voice + wake word | AbuZar | Windows-only hardware, cannot be tested here |
| Centralised `STRINGS` table | Kishan Kumar Rai | Cosmetic; after the functional batches |
