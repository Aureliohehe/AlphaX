# Experiment Registry + Research Plan — TUI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the TUI surfaces for Research Plan confirmation/editing, global Experiments Registry, experiment detail/compare/reproduce, and Inspector experiment summaries, consuming the Python bridge APIs from the backend plan.

**Architecture:** Extend `report/tui` protocol/controller with experiment methods; add pure line builders in `src/session/experiment-builders.ts`; wire plan/registry overlays and state into `app.tsx`; keep existing Composer/Transcript/legacy evaluation workflows working. All rendering remains pure `StyledLine` projections and Ink overlays.

**Tech Stack:** TypeScript, React 19, Ink 7, `ink-testing-library`, Node test runner (`node --test`).

**Spec:** `docs/superpowers/specs/2026-12-26-experiment-registry-research-plan-design.md`

**Prerequisite:** Backend plan `docs/superpowers/plans/2026-12-26-experiment-registry-backend.md` must be completed first (bridge APIs and response shapes).

## Global Constraints

- TUI is a projection/client only; never compute fingerprints, approve plans, or fabricate metrics/checks in TypeScript.
- Plan approval/editing/rejection is overlay-exclusive: its keys must not leak to Composer or other panes.
- `Ctrl+R` opens the global Experiments Registry; keep legacy evaluation history accessible via `/history` until later phases; do not add new global shortcuts.
- Inspector keeps interactive evaluation controls under `EVALUATIONS`; add a read-only `EXPERIMENTS` summary section for session experiments. Do not break retry/run evaluation workflow.
- All overlays/builders must be width-safe at 40/80/120 columns and CJK-aware; use existing `Overlay`, `LinesView`, `clipStyledLine`, alignment helpers and theme tokens.
- Reproduce always shows child as `awaiting_confirmation`; no automatic execution.
- Never render `—` as zero or a made-up metric; preserve `Pending/Unverified` checks and `SIMULATED` Prototype behavior.

## Review Focus

1. **Overlay key isolation:** Plan/Registry/Edit/Compare overlays must swallow `Enter`, `e`, `Esc`, `Tab`, arrows, `d`, `r`, and typing so Composer cannot send/receive them; test in Tasks 3/4.
2. **Stale/error feedback:** bridge errors (unapproved revision, stale plan, compare count, reproduce scope mismatch) must surface in overlay without closing or corrupting state; test in Tasks 3/4.
3. **Pending plan discovery:** after session open and after a turn that proposes a plan, experiments must refresh and auto-open the plan overlay exactly for the latest awaiting plan; test in Task 3.
4. **Legacy evaluation compatibility:** existing session evaluations still display/run/retry via EVALUATIONS and `/history`, while unregistered legacy rows never appear in Experiments Registry; test in Task 4.
5. **Narrow/CJK width safety:** plan/registry/detail/compare/editor lines must clip/pad cleanly at 40/80 columns with long hypotheses/expressions/IDs; test in Task 2.

---

### Task 1: Protocol types and controller bridge methods

**Files:**
- Modify: `report/tui/src/bridge/protocol.ts`
- Modify: `report/tui/src/controller.ts`
- Modify: `report/tui/test/controller.test.ts`

**Interfaces:**
- Protocol types (snake_case fields matching Python bridge JSON):
  - `ResearchProtocol` (`market`, `universe`, `as_of`, `train_start`, `train_end`, `validation`, `prediction_horizons`, `metrics`, `primary_metric`, `control_text`, `variant_text`, `falsification_criteria`, `notes`)
  - `ResearchPlan` (`revision`, `plan_id`, `state`, `hypothesis`, `protocol`, `plan_fingerprint`, `config_fingerprint`, `dataset_fingerprint`, `code_version`, `created_at`, `approved_at`, `created_from`)
  - `ExperimentPrimaryMetric`, `ExperimentSummary`, `ExperimentEvidence`, `ExperimentArtifact`, `ExperimentCheck`, `ExperimentDetail` (extends summary with `active_plan`, `revisions`, `evidence`, `artifacts`, `checks`)
  - `ExperimentComparison` (`base`, `current`, `rows: Array<{field, base, current, delta, changed}>`)
- `TuiController` methods:
  - `listExperiments(sessionId?: string): Promise<ExperimentSummary[]>`
  - `getExperiment(experimentId: string): Promise<ExperimentDetail>`
  - `approvePlan(experimentId: string, revision: number): Promise<ExperimentDetail>`
  - `editPlan(experimentId: string, baseRevision: number, patch: Record<string, unknown>): Promise<ExperimentDetail>`
  - `rejectPlan(experimentId: string, revision: number): Promise<ExperimentDetail>`
  - `reproduceExperiment(experimentId: string, targetSessionId?: string): Promise<ExperimentDetail>`
  - `compareExperiments(experimentIds: [string, string]): Promise<ExperimentComparison>`

- [ ] **Step 1: Write failing controller tests**

Extend `test/controller.test.ts` fake bridge request recorder:
- each method calls exact bridge method/params (`list_experiments` with `sessionId`, `approve_plan` with `experimentId/revision`, etc.);
- methods return typed results and preserve errors as `BridgeError` messages;
- `approvePlan`/`editPlan`/`rejectPlan`/`reproduceExperiment` call `notify()` state update; no change to session `running` semantics.

- [ ] **Step 2: Run test and confirm failure**

Run: `node --import tsx --test test/controller.test.ts`
Expected: FAIL because controller methods/types do not exist (typecheck/tests).

- [ ] **Step 3: Implement protocol types and methods**

Add interfaces to `protocol.ts`; add controller wrapper methods using `this.bridge.request`, with minimal validation of IDs/revision and `this.notify()` after detail mutations. Do not duplicate backend business validation.

- [ ] **Step 4: Run typecheck/controller tests**

Run: `npm --prefix report/tui run typecheck && node --import tsx --test report/tui/test/controller.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add report/tui/src/bridge/protocol.ts report/tui/src/controller.ts report/tui/test/controller.test.ts
git commit -m "feat(tui): add experiment registry bridge methods"
```

---

### Task 2: Pure Research Plan / Experiments builders

**Files:**
- Create: `report/tui/src/session/experiment-builders.ts`
- Create: `report/tui/test/experiment-components.test.ts`

**Interfaces:**
- Produces:
  - `PLAN_EDIT_FIELDS: Array<{key, label, kind: 'text'|'date'|'select'}>`
  - `planEditPatch(values: Record<string,string>): Record<string, unknown>` — converts editor state to backend patch (`hypothesis`, `falsification_criteria`, `validation`, `notes`, `primary_metric`).
  - `buildResearchPlanLines(plan: ResearchPlan, options: { width: number; variant?: 'overlay'|'inspector'; error?: string | null }): StyledLine[]`
  - `buildPlanEditorLines(plan: ResearchPlan, fieldIndex: number, values: Record<string,string>, options: { width: number; error?: string | null }): StyledLine[]`
  - `buildExperimentRegistryLines(experiments: ExperimentSummary[], options: { width: number; selectedIndex: number; checkedIds: string[]; error?: string | null }): StyledLine[]`
  - `buildExperimentDetailLines(detail: ExperimentDetail, options: { width: number }): StyledLine[]`
  - `buildExperimentCompareLines(comparison: ExperimentComparison, options: { width: number }): StyledLine[]`
- Outputs follow existing Quiet Quant builder conventions (headers `◇ RESEARCH PLAN`, `◇ EXPERIMENTS`, `◇ EXPERIMENT`, `EXPERIMENT DIFF`; accent selection, warning/error roles, all lines clipped to width).

- [ ] **Step 1: Write failing builder tests**

`test/experiment-components.test.ts` (use fixtures matching backend JSON):
- Plan overlay displays `◇ RESEARCH PLAN`, id/revision, `Awaiting confirmation`, hypothesis, Universe, Training/Validation, Horizons, Metrics (`Rank IC`, `ICIR`), Control/Variant text, Falsification, and footer `Enter Approve · e Edit · Esc Cancel`; validation shows `(Pending)`/`Unverified` and never fabricated checked state.
- Plan inspector variant compact width 40 clips long hypothesis/expressions without overflow; error line shown in error role.
- Plan editor lists editable fields with selected marker and values; invalid error shown; `planEditPatch` maps validation dates and primary metric fields correctly (null validation when blank).
- Registry shows count, experiment ID, stage, primary metric text or `—`, duplicate marker, selected/checked markers; empty state `No registered experiments`; footer keys `Enter Inspect · Space Select · d Compare · r Reproduce · Esc Close`; selected row uses accent; checked rows use clear marker.
- Detail shows Hypothesis, Protocol, Scope/dataset fingerprint, Code version, Evidence, Artifacts, Checks with states; missing code/fingerprint shows warning/`—`; pending checks display `Pending/Unverified`.
- Compare shows base → current ids and diff rows (hypothesis/protocol/fingerprints/evidence count/primary metric), `changed`/`—`; width 40 clips cleanly.
- All tests assert `plainLines` width <= requested width where practical via helper.

- [ ] **Step 2: Run tests and confirm failure**

Run: `npm --prefix report/tui run typecheck && node --import tsx --test report/tui/test/experiment-components.test.ts`
Expected: FAIL missing module.

- [ ] **Step 3: Implement builders**

Use `clipStyledLine`, `fillLineBackground`, `twoSided`, `alignCell`, `truncateDisplay`, `wrapDisplay`; do not compute metrics/checks; rely on backend projections. Limit editable TUI fields to text/date/select fields in `PLAN_EDIT_FIELDS` (hypothesis, falsification, validation start/end, notes, primary metric horizon/metric/role); control/variant expressions displayed read-only.

- [ ] **Step 4: Run builder tests/typecheck**

Run: `npm --prefix report/tui run typecheck && node --import tsx --test report/tui/test/experiment-components.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add report/tui/src/session/experiment-builders.ts report/tui/test/experiment-components.test.ts
git commit -m "feat(tui): add research plan and experiment registry builders"
```

---

### Task 3: Research Plan overlay/editor and session refresh wiring

**Files:**
- Modify: `report/tui/src/app.tsx`
- Modify: `report/tui/src/screens/SessionScreen.tsx` (accept/pass `pendingPlan` and experiment summaries)
- Modify: `report/tui/src/session/builders.ts` — `buildSessionInspectorLines` accepts optional `pendingPlan?: ResearchPlan | null`; renders compact `RESEARCH PLAN` section via `buildResearchPlanLines(plan,{width,variant:'inspector'})` so approved/awaiting plan context stays visible after overlay closes
- Create: `report/tui/test/app-experiments.test.tsx`

**Interfaces:**
- App state additions: `experiments: ExperimentSummary[]`, `planDetail: ExperimentDetail | null`, plan edit state (`planEditField`, `planEditValues`, `planError`), overlay kinds `'plan' | 'plan-edit'`; passes `pendingPlan={planDetail?.active_plan ?? null}` to `SessionScreen`.
- Calls `refreshExperiments` after initial session open/refresh, `turn_finished`, `evaluation_finished`, and plan mutation responses.
- If latest session experiment has `plan_status === 'awaiting_confirmation'`, fetch detail via `getExperiment` and auto-open `plan` overlay once per revision (track opened experiment id/revision so error/redraw doesn't reopen in loop).
- Plan keys: `Enter` → `approvePlan`; `e` → open editor; `Esc` → `rejectPlan`; editor `Tab`/`Shift+Tab` focus fields, typing/backspace edit, `Enter` save via `editPlan` and return to plan overlay/new revision, `Esc` return to plan overlay without mutation.
- Mutations blocked with error when controller/backend busy; errors shown in overlay; no keys reach composer.

- [ ] **Step 1: Write failing app interaction tests**

Create `test/app-experiments.test.tsx` with a fake `BridgeLike` supporting `list_sessions`, `open_session`, `refresh`, `list_experiments`, `get_experiment`, `approve_plan`, `edit_plan`, `reject_plan`, `send`:
- Opening a session with an awaiting plan auto-opens overlay; `Enter` calls approve_plan and closes/updates status; composer draft/input unaffected.
- `e` opens editor; change hypothesis; `Enter` calls edit_plan with patch + base revision; backend returns revision 2 awaiting; Esc exits editor without call.
- Esc in plan overlay calls reject_plan; overlay closes; no send/create calls.
- Approve error from bridge renders error and keeps overlay open.
- Normal turn completion returning an awaiting plan triggers refresh + overlay; approved/executed plan does not auto-open.
- Overlay key exclusivity: typing while plan overlay open does not alter draft or trigger slash/send.
- Inspector builder with `pendingPlan` renders `RESEARCH PLAN` compact section with id/status/hypothesis; width 38 clips cleanly.

- [ ] **Step 2: Run tests and confirm failure**

Run: `npm --prefix report/tui run typecheck && node --import tsx --test report/tui/test/app-experiments.test.tsx`
Expected: FAIL missing overlay/state/handlers.

- [ ] **Step 3: Implement plan overlays and refresh**

Add overlay kinds and state/handlers in `app.tsx`; use `Overlay` with `Research Plan` / `Edit Research Plan` titles and new builders. Reuse `LinesView`. Ensure controller refresh watchers check `screen === 'session'` and don't run during `prototype`. Pass `experiments` into `SessionScreen`/`buildSessionInspectorLines` without altering evaluation behavior in this task.

- [ ] **Step 4: Run plan app tests + existing app tests**

Run: `npm --prefix report/tui run typecheck && node --import tsx --test report/tui/test/app-experiments.test.tsx report/tui/test/app-core.test.tsx report/tui/test/app-features.test.tsx`
Expected: PASS (update only assertions affected by Evals/Experiments naming later in Task 4).

- [ ] **Step 5: Commit**

```bash
git add report/tui/src/app.tsx report/tui/src/screens/SessionScreen.tsx report/tui/src/session/builders.ts report/tui/test/app-experiments.test.tsx
git commit -m "feat(tui): add research plan approval and editing overlays"
```

---

### Task 4: Experiments Registry, detail, compare, reproduce, Inspector split, tests

**Files:**
- Modify: `report/tui/src/app.tsx`
- Modify: `report/tui/src/screens/SessionScreen.tsx`
- Modify: `report/tui/src/session/builders.ts`
- Modify: `report/tui/src/screens/HelpScreen.tsx` (Ctrl+R description, `/history` legacy note, plan/registry keys)
- Modify: `report/tui/test/app-experiments.test.tsx`
- Modify: `report/tui/test/app-features.test.tsx`
- Modify: `report/tui/test/session-real.test.tsx`
- Modify: `report/tui/test/cli.test.ts` / `pty.test.ts` only if expected text changes

**Interfaces:**
- Overlay kinds add `'experiments' | 'experiment-detail' | 'experiment-compare'`.
- `Ctrl+R` opens global `◇ EXPERIMENTS` overlay; `/history` keeps existing session evaluation history overlay (legacy path).
- Registry keys: `↑/↓` select; `Space` toggle selection max 2; `Enter` fetch `getExperiment` → detail overlay; `d` requires 2 selected → `compareExperiments` → compare overlay; `r` on selected → `reproduceExperiment` → refresh + open returned child detail/plan awaiting overlay; `Esc` closes; errors shown.
- Detail overlay read-only; `Esc` returns to registry; compare `Esc` returns to registry.
- Inspector `buildSessionInspectorLines`:
  - Existing evaluation list heading renamed `EVALUATIONS` and retains interactive selection/run/retry/detail behavior.
  - Add optional `experiments?: ExperimentSummary[]`; when supplied render `EXPERIMENTS` section with session experiments (`id`, stage, metric/`—`) and hint `Ctrl+R Inspect`; empty state `No registered experiments`; no new arrow behavior in Inspector.

- [ ] **Step 1: Write failing registry tests**

Extend `app-experiments.test.tsx`:
- After session open, `Ctrl+R` opens `◇ EXPERIMENTS`, lists global experiments from `list_experiments`; arrows move selection; `Space` selects max 2; `d` calls compare with selected ids and renders diff; `r` calls reproduce and shows child or pending plan; `Enter` calls get_experiment and opens detail; Esc returns/closes.
- Bridge errors (compare requires 2, scope mismatch reproduce) appear in overlay without closing/crashing.
- `/history` still opens legacy `EXPERIMENT HISTORY` for session evaluations.
- Inspector shows `EXPERIMENTS` summary when experiments supplied and still allows evaluation run/retry under `EVALUATIONS`; empty experiments section shows `No registered experiments`.
- Updated existing tests: any `Ctrl+R` → `EXPERIMENT HISTORY` test uses `/history`; any Inspector heading `EXPERIMENTS N` for evaluations becomes `EVALUATIONS N`; new registry behavior covered separately.

- [ ] **Step 2: Run tests and confirm failure**

Run: `npm --prefix report/tui run typecheck && node --import tsx --test report/tui/test/app-experiments.test.tsx report/tui/test/app-features.test.tsx report/tui/test/session-real.test.tsx`
Expected: FAIL before registry implementation/test updates.

- [ ] **Step 3: Implement registry overlays and Inspector split**

Add registry state in `app.tsx`; implement request methods and overlay input routing with exclusive overlays; refresh experiments after mutations. Update `buildSessionInspectorLines` with `experiments` optional and rename existing evaluation heading; ensure height/dense behavior remains within 80x24. Update Help/status hints minimally (`Ctrl+R Experiments`).

- [ ] **Step 4: Run all TUI tests + build/typecheck**

Run:
```bash
cd /root/infra/alpha/report/tui
npm run typecheck
npm run build
npm test
```
Expected: PASS (all existing 89+ tests + new tests).

- [ ] **Step 5: Commit**

```bash
git add report/tui/src/app.tsx report/tui/src/screens/SessionScreen.tsx report/tui/src/session/builders.ts report/tui/src/screens/HelpScreen.tsx report/tui/test
git commit -m "feat(tui): add experiments registry, detail, compare and reproduce views"
```

---

### Task 5: Docs, fixture verification, and final Phase 1 acceptance

**Files:**
- Modify: `report/tui/DESIGN.md` (Phase 1 Research Plan/Registry interaction/architecture notes)
- Modify: `README.md` and `quant-method/alphacrafter/README.md` (brief Phase 1 workflow/keys note)
- Modify: `report/tui/test/fixtures/seed_session.py` or add fixture helper only if needed to seed an awaiting plan for screenshot/tests
- Add: `report/tui/docs/screenshots/phase1/` terminal captures if feasible (Plan overlay, Experiments Registry, Detail/Compare, Narrow) generated from real bridge/fixture

- [ ] **Step 1: Add fixture coverage if not already covered**

Ensure `seed_session.py` or a companion fixture creates: one completed registered experiment with evidence, one awaiting plan, one duplicate/approved experiment; verify via real bridge methods without modifying Prototype simulated data.

- [ ] **Step 2: Update docs**

Document Phase 1 workflow (`propose → approve/edit/reject → submit planned evaluation → inspect registry → compare/reproduce`), keys/overlays, legacy `/history`, data honesty/guardrails, and updated `Ctrl+R`. Keep concise and consistent with existing bilingual structure-label convention.

- [ ] **Step 3: Capture real terminal screenshots (if fixture can seed deterministic records)**

Capture at least:
- Research Plan overlay awaiting confirmation (160x54 or 120x34)
- Experiments Registry with multiple experiments
- Experiment detail/checks
- Experiment compare
- Narrow 80x24 Plan/Registry overlay
Save under `report/tui/docs/screenshots/phase1/` and reference in DESIGN.md. If deterministic fixture requires Python step, record command in docs.

- [ ] **Step 4: Full verification**

Run:
```bash
cd /root/infra/alpha
npm --prefix report/tui run typecheck
npm --prefix report/tui run build
make test-tui PYTHON=/root/infra/alpha/.venv/bin/python
make test-alphacrafter PYTHON=/root/infra/alpha/.venv/bin/python
```
Expected: all Node/Ink, Python bridge, core Python, PTY tests pass; CI behaviors unchanged.

- [ ] **Step 5: Commit**

```bash
git add report/tui/DESIGN.md README.md quant-method/alphacrafter/README.md report/tui/docs/screenshots/phase1 report/tui/test/fixtures
git commit -m "docs(tui): document experiment registry and research plan workflow"
```
