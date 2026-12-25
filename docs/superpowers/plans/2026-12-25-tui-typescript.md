# AlphaX TUI TypeScript Refactor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the Python Textual TUI with a TypeScript/React/Ink terminal UI backed by the existing Python research session/agent/evaluation core through a JSON Lines stdio bridge.

**Architecture:** `report/tui` is a standalone npm/TypeScript package (React 19 + Ink 7) that starts one Python child process (`python -m alphax.tui_bridge --store <path>`). The bridge exposes session, branch, streaming send/cancel, and evaluation methods plus async events over JSON Lines; TypeScript owns presentation, temporary streaming drafts, layout/theme/preferences, and terminal cleanup. Python keeps all SQLite, agent, evaluation, lock, endpoint, and credential logic.

**Tech Stack:** TypeScript 6, Node `^22.19 || >=24`, React 19.2.3, Ink 7.1.1, `ink-testing-library` 4.0.0, `tsx` 4.23.16, `node:test`, CSS-free terminal theming, stdio JSONL bridge.

**Spec:** `docs/superpowers/specs/2026-12-25-tui-typescript-design.md`

## Global Constraints

- Python remains the sole source of truth for SQLite sessions, research agent runs, pair evaluations, locks, endpoint validation, store permissions, and credentials.
- Bridge stdout must contain only protocol JSON Lines; all diagnostics go to stderr; never print model keys.
- Keep existing CLI entry `python quant-method/alphacrafter/run_research_session.py --store <path> tui [--prototype] [--session ID] [--branch ID] [--theme NAME]` and `./tui`; default store is `research-local` / `ALPHAX_TUI_STORE`.
- Preserve themes `alpha-night`, `alpha-day`, `ansi`, `auto`; preference file `${XDG_CONFIG_HOME:-~/.config}/alphax/tui.json`; never persist secrets; `NO_COLOR` / `TERM=dumb` refusal behavior remains unless the launcher intentionally clears `NO_COLOR` as today.
- Preserve keyboard/slash behavior from `quant-method/alphacrafter/README.md` TUI section: Enter send, Shift+Enter/Ctrl+J newline, running Esc/Ctrl+C cancel, idle Ctrl+C/D double-exit after draft clear, Tab branches, Ctrl+B evals, Ctrl+E earlier turns, Ctrl+O tool details, Ctrl+R refresh, `?` help; slash `/sessions /new /branch /evals /theme /help /quit`.
- TypeScript package lives at `report/tui/`; use npm and commit `package-lock.json`; core Python tests must pass without Node or Textual installed.
- Sanitize all model/tool/session text for terminal display: strip ANSI/OSC/C0/C1 control sequences while preserving `\n` and `\t`.
- Do not rewrite or delete `report/web`; do not copy dsh-TUI's Node/Cordis runtime. Keep MIT attribution in `docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md`.

## Review Focus

- Python bridge stdout pollution by library warnings/prints or Unicode encoding: protocol must remain strict JSONL with `ensure_ascii=False` and all diagnostics on stderr.
- Bridge process cleanup races on cancel/EOF/SIGTERM/abnormal TS exit: no lingering worker/lock and stderr/exit status remains actionable.
- Untrusted model/tool text containing ANSI/OSC/control sequences or CJK wide chars must neither inject terminal control nor overflow 40-column layouts.
- External CLI/Web lock busy, stale `running` turn recovery, and evaluation unavailable/artifact-missing states must remain visible and non-destructive.
- Secret handling and command errors: missing model key, endpoint validation error, store permission error, and malformed bridge messages must show actionable text without leaking env values or crashing the UI.

---

### Task 1: Python JSON Lines bridge — navigation/session methods

**Files:**
- Create: `quant-method/alphacrafter/alphax/tui_bridge.py`
- Test: `quant-method/alphacrafter/tests/test_tui_bridge.py`

**Interfaces:**
- Consumes: existing `ResearchSessions`, `prepare_scope` from `research_pair`, `MAIN_BRANCH`, `lock_run/RunLockBusy`, and serialization compatible with `run_research_session.py`.
- Produces:
  - `class BridgeError(Exception)` with `code: str`.
  - `class TuiBridge` with `handle(request: dict) -> dict | None` and `serve(stdin, stdout) -> int`.
  - Request envelope `{"id": str, "method": str, "params": dict}`; response `{"id": str, "ok": true, "result": ...}` or `{"id": str, "ok": false, "error": {"code": str, "message": str}}`.
  - Methods: `list_sessions({query?: string}) -> dict[]`, `create_session({config: object, baseDir: string, model: {name, baseUrl}}) -> {sessionId: string, show: object}`, `open_session({sessionId, branchId?: string}) -> {show: object}`, `refresh({}) -> {show: object | null}`, `switch_branch({branchId: string}) -> {show: object}`, `fork_branch({fromTurnId: number, name?: string}) -> {branch: object, show: object}`, `close({}) -> {}`.
  - CLI: `python -m alphax.tui_bridge --store <path>`; one JSON request per stdin line, one JSON response/event per stdout line.

- [ ] **Step 1: Write failing tests** in `tests/test_tui_bridge.py` using a temporary synthetic panel/calendar/store and subprocess + in-process `TuiBridge`. Test names:
  - `test_list_requires_empty_store_returns_empty_list`
  - `test_create_opens_and_lists_session_in_newest_first_order`
  - `test_invalid_scope_returns_structured_error_without_creating_session`
  - `test_open_unknown_session_and_branch_return_actionable_errors`
  - `test_fork_and_switch_branch_isolate_history`
  - `test_unicode_prompt_and_structured_diagnostics_keep_stdout_jsonl`
- [ ] **Step 2: Run red tests** `cd quant-method/alphacrafter && ../../.venv/bin/python -m unittest tests.test_tui_bridge -v`; expect import failure for missing bridge module.
- [ ] **Step 3: Implement `TuiBridge` navigation methods and `serve`** using `ResearchSessions`, `prepare_scope`, `TuiController`-equivalent busy/external-lock checks (do not import `alphax.tui.*`; the Python Textual package will be deleted). Map `ValueError/RunLockBusy/OSError/sqlite3.Error` to `{code, message}`; print only `json.dumps(payload, ensure_ascii=False, allow_nan=False)` with flush to stdout.
- [ ] **Step 4: Run tests green** with the same command; expect all green and stdout containing one JSON line per request.
- [ ] **Step 5: Commit** `git add quant-method/alphacrafter/alphax/tui_bridge.py quant-method/alphacrafter/tests/test_tui_bridge.py && git commit -m "feat(alphax): add JSONL bridge for TypeScript TUI"`.

### Task 2: Python bridge — streaming send/cancel and evaluations

**Files:**
- Modify: `quant-method/alphacrafter/alphax/tui_bridge.py`
- Test: `quant-method/alphacrafter/tests/test_tui_bridge.py`

**Interfaces:**
- Consumes: Task 1 request/response envelope and `TuiBridge`.
- Produces:
  - `send({prompt: string, requestId?: string}) -> {requestId: string}`; emits events `{"event":"agent_event","requestId":..., "kind":..., "data":...}`, `{"event":"turn_finished","requestId":..., "result":...}`, `{"event":"turn_failed","requestId":..., "error":...}`.
  - `cancel({}) -> {cancelled: boolean}`.
  - `start_evaluation({evaluationId: string}) -> {evaluationId: string}` / `retry_evaluation({evaluationId: string}) -> {evaluationId: string}`; emits `{"event":"evaluation_finished","evaluationId":..., "result":...}` or `evaluation_failed` error.
  - Thread-safe event writer preserving one JSON object per line; cancel sets `is_cancelled`; EOF/`close` cancels active work and joins worker(s) with bounded timeout.
- [ ] **Step 1: Write failing tests** in `tests/test_tui_bridge.py` with controlled local model stubs (`TuiBridge(..., model=fake, evaluator=fake)`), including:
  - `test_send_streams_text_deltas_and_terminal_result`
  - `test_cancel_sets_cancelled_status_and_releases_lock`
  - `test_send_while_running_is_rejected_until_finished`
  - `test_start_and_retry_evaluation_emit_terminal_events`
  - `test_stdin_eof_cancels_worker_and_exits_zero`
  - `test_secret_env_value_never_appears_in_stdout_or_stderr`
- [ ] **Step 2: Run red tests**; expect missing methods/events failures.
- [ ] **Step 3: Implement worker threads, queue/writer lock, cancel and evaluation dispatch** matching existing `TuiController` semantics (serialize `run_agent` events; sanitize no text in bridge except JSON escaping). Ensure `close`/EOF waits bounded (`2s`) and exits.
- [ ] **Step 4: Run bridge tests plus existing `tests.test_research_session`**; expect all green.
- [ ] **Step 5: Commit** `git commit -am "feat(alphax): stream research turns through TUI bridge"`.

### Task 3: TypeScript package scaffold, theme, layout and preferences

**Files:**
- Create: `report/tui/package.json`, `report/tui/package-lock.json`, `report/tui/tsconfig.json`, `report/tui/src/theme.ts`, `report/tui/src/layout.ts`, `report/tui/src/prefs.ts`, `report/tui/test/theme.test.ts`, `report/tui/test/layout.test.ts`, `report/tui/test/prefs.test.ts`.
- Modify: `.gitignore` only if needed for `report/tui/dist/` or `node_modules/` (npm install typically ignored by repo conventions).

**Interfaces:**
- Produces:
  - `theme.ts`: `type ThemeName = 'alpha-night'|'alpha-day'|'ansi'|'auto'`; `type Theme = { name: string; colors: Record<string,string>; ansi: boolean; noColor: boolean }`; `getTheme(name)`, `resolveTheme(preference, {env, background, persisted})`, `interactiveSupported(env)`, `parseBackgroundResponse(text)`, `detectBackground(timeoutMs)`.
  - `layout.ts`: `CHAT_MIN_COLUMNS=64`, `PANEL_MIN_COLUMNS=28`, `DIVIDER_COLUMNS=1`, `DEFAULT_RATIO=0.68`, `ZOOM_TARGET_RATIO=0.20`, `RESIZE_STEP_COLUMNS=4`, `TOO_SMALL_COLUMNS=32`; `canSplit`, `ratioRange`, `clampRatio`, `resolveSplit`, `resolveZoom`, `resolveGeometry`, `nudgeRatio`, `modeFor`, `layoutInfo`, `displayWidth(text)`, `truncateDisplay(text,width)`.
  - `prefs.ts`: `prefsPath(env)`, `loadPrefs(path?, env?)`, `savePrefs(prefs, path?, env?)`, `updatePref(path, key, value, env?)` with defaults `{theme:'alpha-night', recent_session:null, recent_branch:null, sidebar_open:true, keymap:{}}`.
- Dependencies to pin: `react@19.2.3`, `ink@7.1.1`, `ink-testing-library@4.0.0`, `@types/react@^19.2.0`, `typescript@6.0.3`, `tsx@4.23.16`; scripts `typecheck`, `build`, `test`.
- [ ] **Step 1: Write failing tests** porting assertions from existing Python `test_tui_theme.py`, `test_tui_layout.py`, `test_tui_prefs.py`: split boundaries 92/93, 120 split 81/38, zoom chat=64, ratio clamp/nudge, CJK display width/truncation, themes required roles, auto background, ANSI/no-color, corruption fallback, no secret keys persisted.
- [ ] **Step 2: Run red tests** `cd report/tui && npm install && npm test`; expect module-not-found failures.
- [ ] **Step 3: Implement `theme.ts`, `layout.ts`, `prefs.ts`** with the exact Python values/behavior; use `node:fs`, `node:path`, `node:os`; do not add a runtime dependency for width unless Ink transitive is verified (simple Unicode/EAW width helper acceptable and tested on CJK/combining).
- [ ] **Step 4: Run green tests + `npm run typecheck`**; expect pass.
- [ ] **Step 5: Commit** `git add report/tui && git commit -m "feat(tui): scaffold TypeScript TUI and pure UI kernels"`.

### Task 4: TypeScript bridge client, protocol types and view/controller state

**Files:**
- Create: `report/tui/src/bridge/protocol.ts`, `report/tui/src/bridge/client.ts`, `report/tui/src/view.ts`, `report/tui/src/controller.ts`; tests `test/bridge.test.ts`, `test/view.test.ts`, `test/controller.test.ts`.

**Interfaces:**
- Consumes: Task 1/2 protocol shapes; `theme.ts`, `layout.ts`, `prefs.ts`.
- Produces:
  - `protocol.ts`: request/response/event TypeScript types matching bridge JSON.
  - `BridgeClient` with `start()`, `request(method, params)`, `onEvent(handler)`, `close(timeoutMs)`; spawns python resolver order (`ALPHAX_PYTHON`, `VIRTUAL_ENV/bin/python`, repo `.venv/bin/python`, `python3`), cwd repo root, `PYTHONPATH=quant-method/alphacrafter`; rejects with `BridgeError { code, message }`.
  - `view.ts`: `sanitizeTerminalText`, `projectTurns`, `applyLiveEvent`, `evaluationCards`, `sessionRows`, `statusLine`, `parseSlashCommand`.
  - `controller.ts`: `TuiController` typed actions matching bridge methods, running/cancelling/evaluationRunning state, `pollEvents` coalescing events, busy/recovery error state; constructor accepts `BridgeLike` for tests.
- [ ] **Step 1: Write failing tests**:
  - `bridge.test.ts`: spawn fake python child script or fake spawn emitting JSONL; handle chunked lines, malformed JSON, error responses, event dispatch, close on timeout.
  - `view.test.ts`: port existing sanitizer invariants (ANSI SGR/OSC/incomplete ESC/C1 preserved `\n\t`), tool cards/compaction, live delta accumulation, evaluation unavailable/can_start flags, slash parser unknown command.
  - `controller.test.ts`: fake bridge path `create → list/open → send streaming/cancel → next turn → fork/switch → start/retry evaluation → unavailable`; busy switch rejection; lock-busy error; `close` cleanup.
- [ ] **Step 2: Run red tests**; expect missing modules.
- [ ] **Step 3: Implement protocol, client, view projection and controller** using pure functions and injected bridge; EventEmitter or callback event queue; no Ink imports in controller/view.
- [ ] **Step 4: Run green tests + typecheck**; commit `git commit -am "feat(tui): add bridge client and headless controller"`.

### Task 5: Ink app shell — Home, Session, streaming input, cancel/cleanup

**Files:**
- Create: `report/tui/src/cli.tsx`, `report/tui/src/app.tsx`, `report/tui/src/screens/HomeScreen.tsx`, `report/tui/src/screens/SessionScreen.tsx`, `report/tui/src/components/*`, `report/tui/test/app-core.test.tsx`, `report/tui/test/cli.test.tsx`.
- Modify: `report/tui/package.json` test/build scripts.

**Interfaces:**
- Consumes: controller/view/theme/layout/prefs from Tasks 3–4.
- Produces: `main()`/CLI arg parsing (`--store`, `--session`, `--branch`, `--theme`, `--prototype`); Ink app with screen state home/session, prompt multiline input (Enter submit, Shift+Enter/Ctrl+J newline), streaming draft, cancel Esc/Ctrl+C, idle Ctrl+C/D double-exit, Ctrl+R reload, Ctrl+E/O/Tab/Ctrl+B hooks reserved for next task.
- [ ] **Step 1: Write failing Ink headless tests** via `ink-testing-library`: empty home text, no-key browse, filter, new-session form validation/create, stream draft before completion, cancel keeps app alive and next turn works, model error/key error visible, 40/80/120 render core content, unmount calls bridge close.
- [ ] **Step 2: Run red tests**; expect missing app modules.
- [ ] **Step 3: Implement Ink shell/screens/components and CLI startup** with theme provider; `NO_COLOR`/`TERM=dumb` check before spawning bridge; sanitize all displayed text; SIGTERM/SIGINT cleanup path.
- [ ] **Step 4: Run green tests + typecheck**; commit `git commit -am "feat(tui): build Ink home and session shell"`.

### Task 6: Ink full interaction — branches, evaluations, overlays, responsive and long sessions

**Files:**
- Create/modify: `report/tui/src/screens/BranchesScreen.tsx`, `EvaluationsPanel.tsx`, `EvaluationDetailScreen.tsx`, `HelpScreen.tsx`, `ThemeScreen.tsx`, `NewSessionScreen.tsx`, `report/tui/src/components/Overlay.tsx`, `report/tui/src/layout.ts` usage in `SessionScreen`, tests `report/tui/test/app-features.test.tsx`.

**Interfaces:**
- Consumes: Task 4 controller/view and Task 5 app shell.
- Produces: complete feature parity: Tab/`/branch` branch switch/create with `fork_branch` errors; Ctrl+B/sidebar/overlay, eval start/retry/unavailable/detail; overlays priority and layered Esc; slash commands plus unknown slash sent as message; help/theme persisted; responsive split thresholds and too-small placeholder; tail window default 20 and load earlier; Ctrl+O tool details; external-lock/interrupted recovery message and reload.
- [ ] **Step 1: Write failing feature tests** porting phase3/phase4 assertions: branch create/switch isolation; eval start/retry/unavailable/missing artifact/detail; 120 wide sidebar split widths, 80 narrow overlay, 40/30/24 too-small; resize preserves draft/focus/scroll/overlay; CJK text no overflow; overlay key exclusivity; help/theme persistence; slash commands; long session tail/load earlier; tool collapse/expand; lock busy + stale interrupted recovery.
- [ ] **Step 2: Run red tests**; expect missing screens/features.
- [ ] **Step 3: Implement screens/overlays/state transitions**; keep rows/panel rendering bounded and batch streaming updates; persist prefs via prefs.ts.
- [ ] **Step 4: Run green tests + typecheck**; commit `git commit -am "feat(tui): complete Ink research session workflows"`.

### Task 7: Entry compatibility and execution workspace prototype

**Files:**
- Modify: `tui` launcher; `quant-method/alphacrafter/run_research_session.py`; create `report/tui/src/prototype/PrototypeScreen.tsx`, `report/tui/src/components/Chrome.tsx`; tests `report/tui/test/prototype.test.tsx`, `tests/test_tui_bridge_cli.py` or extend `test_tui_bridge.py`.
- Modify: `README.md`, `quant-method/alphacrafter/README.md`, `requirements/README.md` docs for Node/npm install and build.

**Interfaces:**
- Consumes: Task 5/6 CLI and screens; Task 1/2 bridge; existing prototype demo behaviors documented in `quant-method/alphacrafter/README.md` (`/run`, `/permission`, `/fail`, `F6`, `Ctrl+B`, `F1`, workspace demo data).
- Produces:
  - `./tui` resolves repo root, checks/built `report/tui/dist/cli.js` (or builds when missing with actionable instruction), passes `ALPHAX_TUI_STORE`/default `research-local`, clears `NO_COLOR` if retained, forwards args, propagates exit code.
  - Python `run_research_session.py tui` resolves Node/TS entry and forwards `--store/--session/--branch/--theme/--prototype`; without Node/build prints install/build command and exits nonzero before touching store.
  - TS prototype screen rendered by Ink with existing dsh-chrome-inspired workspace/theme and demo interactions; no Python Textual imports.
- [ ] **Step 1: Write failing tests** for launcher/shim arg forwarding, missing Node/build error not touching store, prototype screen rendering/keys demo actions.
- [ ] **Step 2: Run red tests**; expect forwarding/prototype missing.
- [ ] **Step 3: Implement launcher, shim and prototype**; update docs with `npm --prefix report/tui ci && npm --prefix report/tui run build` and `./tui` commands.
- [ ] **Step 4: Run green tests + shellcheck/typecheck**; commit `git commit -am "feat(tui): wire TypeScript entry and execution workspace"`.

### Task 8: Remove Python Textual stack, switch CI/Makefile, full validation

**Files:**
- Delete: `quant-method/alphacrafter/alphax/tui/` Python Textual implementation and `tests/test_tui_app.py`, `test_tui_phase3.py`, `test_tui_phase4.py`, `test_tui_pty.py`, `test_tui_prototype.py`, `test_tui_controller.py`, `test_tui_layout.py`, `test_tui_prefs.py`, `test_tui_theme.py`, `test_tui_view.py`, `test_tui_phase0.py` (keep/migrate any pure bridge tests), `requirements/tui.in`, `requirements/tui.lock`.
- Modify: `pyproject.toml` (remove `tui` extra and `alphax.tui` package), `Makefile` (`test-tui` → Node tests + bridge tests; core tests no Textual), `.github/workflows/tests.yml` (replace TUI Python job with Node 24 job + Python bridge tests; keep core jobs without Node/Textual), `docs/alphacrafter/TUI_DESIGN_PLAN.md`, `docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md` (add React/Ink MIT notices), root/AlphaCrafter/requirements README.
- [ ] **Step 1: Write failing validation checks** (a script/Make targets asserting no `textual` in pyproject, no `alphax/tui` import, Node tests run, core tests run with no Node/Textual).
- [ ] **Step 2: Delete old implementation/tests and update config**; keep `docs` TUI design replaced/linked to TypeScript spec; update notice with React/Ink licenses and dsh-TUI pattern attribution.
- [ ] **Step 3: Update CI** Node job: setup-node 24, `npm --prefix report/tui ci`, typecheck, build, test; Python core job stays Textual-free; optional bridge job `make test-tui` or Python unittest bridge. Update Makefile `test-tui` target to run Node tests + bridge tests (no Textual).
- [ ] **Step 4: Full validation**:
  - `npm --prefix report/tui run typecheck && npm --prefix report/tui run build && npm --prefix report/tui test`
  - `make test-alphacrafter PYTHON=.venv/bin/python` and `make test-machine-learn`
  - `make test-tui` and PTY smoke
  - `python -m unittest discover -s integration -p test_workbench_agent.py -v`
  - `ruff check quant-method integration`
  Expect all green; inspect `git grep -n textual` to ensure only docs/migration notes remain.
- [ ] **Step 5: Commit and PR** with final docs/acceptance note.

## Self-Review Notes

- Spec coverage: bridge protocol and Python core reuse (Tasks 1–2), TS pure UI kernels (Task 3), client/view/controller (Task 4), Ink research UI (Tasks 5–6), compatibility launcher + prototype (Task 7), cleanup/CI/docs/license (Task 8).
- Review Focus items are each pinned to tests in Tasks 1, 2, 4, 5, 6, 7.
- Type/name consistency: `BridgeClient` request/event envelope matches `TuiBridge` protocol; controller uses `BridgeLike` and view functions shared across screens; layout constants/roles match existing Python values.
- Open execution choice: implement inline with `executing-plans` or subagent-driven per-task review; tasks 1–2 are backend-coupled, 3–4 pure kernels, 5–8 UI/integration, so sequenced execution is straightforward.
