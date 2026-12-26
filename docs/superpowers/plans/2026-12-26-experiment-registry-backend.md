# Experiment Registry + Research Plan — Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the Python domain/persistence/bridge layer for store-level Experiment Registry, immutable Research Plan revisions, mechanical quality checks, evaluation evidence binding, and plan-gated evaluation execution.

**Architecture:** Add `alphax/research_experiments.py` for schema migration plus pure validation/fingerprint/check projections. Extend `ResearchSessions` in the same SQLite store with transactional plan/registry methods and evaluation gates; expose them through the existing JSONL `TuiBridge`. Keep all existing session/evaluation files and legacy evaluations readable.

**Tech Stack:** Python 3.10+, SQLite, `unittest`, existing `factor_dsl`/`research_pair`/`experiment` helpers; JSON Lines bridge.

**Spec:** `docs/superpowers/specs/2026-12-26-experiment-registry-research-plan-design.md`

**Prerequisite for TUI plan:** `docs/superpowers/plans/2026-12-26-experiment-registry-tui.md` consumes the bridge APIs defined here.

## Global Constraints

- Experiment is a store-level global asset; `session_id`/branch/turn are provenance fields, not ownership boundaries.
- Research Plan must bind the session's pinned scope: `market`, `universe`, `as_of`, `train_start`, `train_end` match `scope`; only `1d`/`5d` horizons and `rank_ic`/`rank_icir`/`coverage`/`turnover` metrics are supported.
- `validation` window is recorded for future use only; Phase 1 has no real OOS evaluator and must report `Pending/Unverified`, never checked.
- Every plan revision is immutable after insert; edits create revision + 1 and reset approval to `awaiting_confirmation`. Data/code drift marks revision/plan `stale`.
- Gate evaluation submission and execution; evidence/metrics/checks filter by active revision + fingerprints. Never publish `result.json` for rejected/stale/mismatched plans.
- `code_version` must distinguish clean commit from dirty worktree; use `commit+dirty:<sha256>` or `null` (never fabricate a commit).
- Guardrails are mechanical only; do not allow LLM-supplied check results.
- Existing sessions/branches/turns/evaluations/artifacts remain readable; old unregistered evaluations stay legacy and are not auto-migrated into fabricated experiments.
- Do not add Python dependencies or modify Prototype simulated data.

## Review Focus

1. **Stale approval between queue and execute:** a plan approved, then edited/rejected or its pinned data/code changed before `evaluate()` must fail without writing `result.json`; test in Task 4.
2. **Revision boundary for evidence:** evidence/metrics from revision 1 must not satisfy active revision 2 checks; test in Task 3.
3. **Ambiguous auto-binding:** zero or multiple approved experiments in a session must not silently pick one; explicit `experiment` binding is required; test in Task 4.
4. **Legacy compatibility:** existing evaluation rows without evidence remain readable and do not appear as registered experiments or fabricate assumptions; test in Tasks 1/3/4.
5. **Scope/fingerprint drift and dirty code:** unsupported metrics/horizons, altered pinned files, validation overlap, and dirty worktree code must be rejected or mark stale; test in Tasks 1/2/4.

---

### Task 1: Schema migration and pure experiment-domain helpers

**Files:**
- Create: `quant-method/alphacrafter/alphax/research_experiments.py`
- Modify: `quant-method/alphacrafter/alphax/research_branches.py` (`migrate` version ceiling/migration chain)
- Modify: `quant-method/alphacrafter/alphax/research_session.py` (`__init__` calls `migrate_experiments`)
- Create: `quant-method/alphacrafter/tests/test_research_experiments.py`

**Interfaces:**
- Produces:
  - `migrate_experiments(db: sqlite3.Connection) -> None`
  - `build_scope_snapshot(scope: dict) -> dict`
  - `verify_scope_snapshot(snapshot: dict) -> None` — recompute pinned panel/calendar file SHA-256 and raise when bytes drifted
  - `dataset_fingerprint(scope: dict) -> str`
  - `code_version_snapshot(repo_root: Path | None = None) -> str | None`
  - `validate_research_plan(plan: dict, scope: dict) -> dict`
  - `research_plan_fingerprint(hypothesis: str, protocol: dict) -> str`
  - `research_config_fingerprint(protocol: dict, scope_snapshot: dict, dataset_fp: str, code_version: str | None) -> str`
  - `build_experiment_checks(experiment: dict, revision: dict | None, evidence: list[dict], *, revision_history_has_evidence: bool = False, duplicate_of: str | None = None) -> list[dict]`
  - `primary_metric_projection(protocol: dict, evaluation_results: list[dict]) -> dict | None`

- [ ] **Step 1: Write failing migration/helper tests**

Add `test_research_experiments.py` covering:
- `ResearchSessions(store)` creates `experiments`, `experiment_plan_revisions`, `experiment_evidence`, `experiment_artifacts`, `PRAGMA user_version = 2`; opening an existing v1 sqlite with a session/turn/evaluation upgrades without losing rows.
- `validate_research_plan` rejects missing hypothesis, unsupported horizon (`20d`), unsupported metric, `control == variant`, scope mismatch (`universe`/`train_end`/`as_of`), and overlapping/out-of-range validation; accepts valid plan and returns canonical `control`/`variant`, `control_text`/`variant_text`, `protocol` with `primary_metric`.
- `research_plan_fingerprint` changes when hypothesis/falsification changes; `research_config_fingerprint` changes with expression/metric/validation/code_version/dataset fingerprint and is stable for reordered dict keys.
- `verify_scope_snapshot` passes for untouched temp panel/calendar, raises `Pinned panel fingerprint changed`/calendar equivalent after modifying file; `build_scope_snapshot` includes input paths and SHA-256 snapshots needed for this check.
- `code_version_snapshot` on a temp git repo returns commit, then `commit+dirty:<64hex>` after modifying a tracked file; returns `None` for non-git directory.
- `build_experiment_checks` returns required names/states: complete protocol `checked`, `date_split` `checked`, missing code version `warning`, missing evidence `pending`, `lookahead_bias`/`survivorship_bias` `unverified`, `out_of_sample_validation`/`cost_and_sensitivity` `pending`, old-revision evidence history `warning`.
- `primary_metric_projection` extracts `5d role=delta metric=rank_ic` from a sample evaluation result and returns `null` when no completed/horizon result exists.

- [ ] **Step 2: Run the new tests and confirm failure**

Run: `cd quant-method/alphacrafter && /root/infra/alpha/.venv/bin/python -m unittest tests.test_research_experiments -v`
Expected: FAIL because `alphax.research_experiments` does not exist.

- [ ] **Step 3: Implement helpers and migration**

Create `research_experiments.py`:
- Define constants for statuses, supported horizons/metrics, check states/names.
- `migrate_experiments`: `CREATE TABLE IF NOT EXISTS` for four tables from the spec; validate old/new `PRAGMA user_version` and set 2; export helper for `ResearchSessions.__init__`.
- `build_scope_snapshot`: copy pinned fields and compute stable `scope_sha256`; include input file paths/SHA-256.
- `verify_scope_snapshot`: stream-hash panel/calendar files from snapshot and raise actionable `ValueError` on drift; approval and execution call it.
- `dataset_fingerprint`: canonical SHA-256 of `data_version` + panel/calendar sha256 inputs.
- `code_version_snapshot`: run `git rev-parse HEAD`, `git status --porcelain`; clean returns commit, dirty returns commit + `dirty:` + SHA-256 of `git diff --binary` plus untracked source paths/content; return `None` if no `.git` or command fails.
- `validate_research_plan`: strict field/type checks; canonicalize expressions with `factor_dsl.canonical_expression`; derive rendered text with `render_expression`; require `primary_metric` `{horizon, metric, role}` with role in `control|variant|delta`; validate validation window if present `train_end < start <= end <= as_of`; return normalized protocol dict.
- Fingerprint helpers using canonical sorted JSON and SHA-256.
- `build_experiment_checks`: deterministic table from spec; include `evidence` marker (hash/row ids or document field).
- `primary_metric_projection`: read `result["horizons"][horizon]` and select role/metric; return `{label, value, text}` using existing formatting conventions (`signNumber` style; value numeric from result or `None`).
- Update `ResearchSessions.__init__` to call `migrate_experiments(db)` after `migrate(db)`; update `research_branches.migrate` to allow user_version <=2 and only perform v0→v1 branch migration.

- [ ] **Step 4: Run helper tests and existing migration tests**

Run: `cd quant-method/alphacrafter && /root/infra/alpha/.venv/bin/python -m unittest tests.test_research_experiments tests.test_research_session -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add quant-method/alphacrafter/alphax/research_experiments.py quant-method/alphacrafter/alphax/research_branches.py quant-method/alphacrafter/alphax/research_session.py quant-method/alphacrafter/tests/test_research_experiments.py
git commit -m "feat(alphax): add experiment registry schema and domain helpers"
```

---

### Task 2: Research Plan lifecycle and registry methods in `ResearchSessions`

**Files:**
- Modify: `quant-method/alphacrafter/alphax/research_session.py`
- Modify: `quant-method/alphacrafter/tests/test_research_experiments.py`

**Interfaces:**
- Produces `ResearchSessions` methods:
  - `create_research_plan(session_id: str, plan: dict, *, branch_id: str = MAIN_BRANCH, source_turn_id: int | None = None, created_from: str = "agent") -> dict`
  - `approve_plan(experiment_id: str, revision: int) -> dict`
  - `edit_plan(experiment_id: str, base_revision: int, patch: dict) -> dict`
  - `reject_plan(experiment_id: str, revision: int) -> dict`
  - `list_experiments(*, session_id: str | None = None, query: str = "", plan_status: str | None = None) -> list[dict]`
  - `get_experiment(experiment_id: str) -> dict`
- `get_experiment` returns detail with `id`, `title`, `parent_experiment_id`, source ids, `plan_status`, `run_status`, `active_revision`, fingerprints, `active_plan` (revision/hypothesis/protocol/fingerprints/state/timestamps), `revisions` summaries, `evidence`, `artifacts`, `checks`, `primary_metric`, `duplicate_of`.
- `list_experiments` returns summaries with `id`, `title`, `plan_status`, `run_status`, `stage`, `primary_metric`, `active_revision`, fingerprints, source ids, `updated_at`, `duplicate_of`.

- [ ] **Step 1: Write failing lifecycle tests**

Add tests for:
- `create_research_plan` creates experiment id `exp-<8hex>`, revision 1, `awaiting_confirmation`, scope snapshot, dataset/code fingerprints; rejects invalid session/unsupported plan/scope mismatch; source session/branch/turn stored.
- `approve_plan` sets revision/plan `approved` and `approved_at`; rejects non-active revision or non-awaiting state; if current code version, session scope snapshot, or actual pinned input file hashes (`verify_scope_snapshot`) differ from revision snapshot, marks revision/plan `stale` and raises actionable `ValueError` (e.g. modify panel file before approval).
- `edit_plan` from awaiting/approved creates revision 2, marks old active revision `superseded`, new state `awaiting_confirmation`; rejects stale `base_revision`; changing protocol updates config fingerprint; old revision row remains queryable.
- `reject_plan` marks active awaiting revision `rejected`; subsequent approval fails; no pending registry summary.
- `get_experiment`/`list_experiments` filter by session/query/status; global list spans multiple sessions; no legacy evaluations appear as experiments.

- [ ] **Step 2: Run tests and confirm failure**

Run: `cd quant-method/alphacrafter && /root/infra/alpha/.venv/bin/python -m unittest tests.test_research_experiments -v`
Expected: FAIL with missing `create_research_plan` etc.

- [ ] **Step 3: Implement lifecycle methods**

Implement in `ResearchSessions` using `self._db()` transactions and helpers from Task 1:
- plan creation transaction inserts `experiments` + revision 1; use uuid4 hex with collision retry; set `title` from truncated hypothesis (or explicit `title`).
- approval/edit/reject state machine with `PRAGMA foreign_keys`; stale checks compare stored `scope_snapshot`/`dataset_fingerprint`/`code_version` against current session scope, call `verify_scope_snapshot` for actual file drift, and call `code_version_snapshot()`; mark stale rows transactionally before raising.
- row projection helpers for summary/detail/checks; `stage` mapper: `Awaiting confirmation`, `Approved`, `Queued`, `Running`, `Training diagnostic`, `Failed`, `Cancelled`, `Rejected`, `Plan stale`.
- `get_experiment` queries active revision, all revision summaries (no raw JSON blobs in list), evidence joined with evaluation status/result, artifacts, and calls `build_experiment_checks`.

- [ ] **Step 4: Run lifecycle tests + existing research_session tests**

Run: `cd quant-method/alphacrafter && /root/infra/alpha/.venv/bin/python -m unittest tests.test_research_experiments tests.test_research_session -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add quant-method/alphacrafter/alphax/research_session.py quant-method/alphacrafter/tests/test_research_experiments.py
git commit -m "feat(alphax): add research plan lifecycle and experiment registry queries"
```

---

### Task 3: Evidence binding, evidence-filtered projections, reproduce and compare

**Files:**
- Modify: `quant-method/alphacrafter/alphax/research_session.py`
- Modify: `quant-method/alphacrafter/tests/test_research_experiments.py`

**Interfaces:**
- Produces:
  - `ResearchSessions.record_experiment_evidence(experiment_id: str, revision: int, session_id: str, evaluation_id: str, *, kind: str = "paired_training_diagnostic") -> dict`
  - `ResearchSessions.reproduce_experiment(experiment_id: str, *, target_session_id: str | None = None) -> dict`
  - `ResearchSessions.compare_experiments(experiment_ids: list[str]) -> dict`
  - `ResearchSessions.show(...)` adds `"experiments": list_experiments(session_id=session_id)` (existing keys unchanged).

- [ ] **Step 1: Write failing evidence/registry tests**

Tests:
- Recording evidence inserts `experiment_evidence` + artifact reference for evaluation `result.json` when published; only active revision/fingerprint evidence feeds `primary_metric`, `run_status`, and `evaluation_evidence` check; revision 1 evidence after revision 2 approval shows history warning and does not populate active metric.
- `reproduce_experiment` on approved/completed source creates child with `parent_experiment_id`, copied hypothesis/protocol, new id, `awaiting_confirmation`; default target is source session; missing source/target or target scope mismatch raises and creates no child; never copies result/evidence.
- `compare_experiments([base, current])` returns base/current summaries + ordered diff rows for hypothesis/protocol/windows/primary metric/fingerprints/evidence count/primary metric values; rejects length != 2.
- `show(session_id)` includes `experiments` summaries for that session without removing `turns/evaluations`.

- [ ] **Step 2: Run tests and confirm failure**

Run: `cd quant-method/alphacrafter && /root/infra/alpha/.venv/bin/python -m unittest tests.test_research_experiments -v`
Expected: FAIL for missing methods.

- [ ] **Step 3: Implement evidence/reproduce/compare**

- Validate evidence references existing experiment/revision and session/evaluation; allow multiple experiments sharing an evaluation only when config fingerprints identical; use `INSERT OR IGNORE`.
- Add helper to find evidence rows for an evaluation (used by execution gate in Task 4).
- Derive `run_status` from current revision evidence statuses: running > queued > latest terminal; update experiment row within transaction.
- Implement `primary_metric` using latest completed evidence result for current revision.
- Implement `reproduce_experiment` preserving protocol but always creating `awaiting_confirmation`, requiring target session scope fingerprint equal source snapshot.
- Implement `compare_experiments` two-id projection; include `duplicate_of`, checks, evidence count, primary metric text/value; no raw AST JSON.
- Extend `show()` with experiment summaries.

- [ ] **Step 4: Run tests**

Run: `cd quant-method/alphacrafter && /root/infra/alpha/.venv/bin/python -m unittest tests.test_research_experiments tests.test_research_session -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add quant-method/alphacrafter/alphax/research_session.py quant-method/alphacrafter/tests/test_research_experiments.py
git commit -m "feat(alphax): bind evaluation evidence to experiments and support compare/reproduce"
```

---

### Task 4: Agent tools, hard plan gate, legacy compatibility, fixture updates

**Files:**
- Modify: `quant-method/alphacrafter/alphax/research_session.py`
- Modify: `quant-method/alphacrafter/alphax/research_context.py`
- Modify: `quant-method/alphacrafter/tests/test_research_session.py`
- Modify: `quant-method/alphacrafter/tests/test_tui_bridge.py`
- Modify: `report/tui/test/fixtures/seed_session.py`

**Interfaces:**
- Produces agent tools:
  - `propose_research_plan` params `("plan",)` → creates latest awaiting plan; returns `{experiment_id, revision, plan_fingerprint, status, ...summary}`.
  - `submit_planned_pair_evaluation` params `("experiment", "control", "variant")`, where `experiment` is `{id: str, revision: int}`; validates approved active revision + canonical pair match; creates/reuses evaluation and writes evidence; returns evaluation summary + `experiment_id`/`revision`.
  - Existing `submit_pair_evaluation` remains same params `("control","variant")`, now auto-binds only if exactly one approved experiment exists in the session, otherwise raises actionable error; calls same planned submission path.
- `ResearchSessions.evaluate` enforces evidence-linked plan/revision/fingerprint/scope/code checks before executing; legacy evaluations without evidence remain runnable/readable.
- `ResearchContext` prompt instructs plan-first workflow and experiment ID citation.

- [ ] **Step 1: Write failing gate/tool tests**

Add/update tests:
- Agent prompt `propose_research_plan` creates awaiting experiment; after `approve_plan`, `submit_planned_pair_evaluation` queues evaluation and links evidence; wrong revision/pair/scope/plan status returns tool error or `ValueError` and creates no evaluation.
- `submit_pair_evaluation` without approved plan errors; with two approved plans errors listing ids; with one approved binds that experiment.
- Queue evaluation, then `edit_plan` or `reject_plan` or simulate code/data snapshot drift, then `evaluate()` raises and evaluation has `failed` status, no `result.json`; matching approved current plan evaluates successfully and evidence/primary metric appear.
- Legacy evaluation inserted with old path/no evidence still readable; `evaluate` legacy path allowed only without evidence (explicit test), and `list_experiments` never lists it.
- Update existing `test_research_session.py` helpers to create/approve a plan before machine invocations; `test_tui_bridge.py` FakeModel eval path updated; `seed_session.py` creates two approved experiments and uses `submit_planned_pair_evaluation` for window 5/9 pairs so existing PTY fixture still produces evaluations.

- [ ] **Step 2: Run Python tests and confirm failures**

Run: `cd quant-method/alphacrafter && /root/infra/alpha/.venv/bin/python -m unittest tests.test_research_session tests.test_tui_bridge -v`
Expected: FAIL before implementation/updates.

- [ ] **Step 3: Implement tools and execution gate**

- Extend `_tools(session_id, scope, context, turn_id=None)` with `propose_research_plan`, `submit_planned_pair_evaluation`; require closed over `turn_id`; tool args strict dict per `research_agent._tool_result`.
- Add internal helper `_submit_pair_for_experiment(session_id, experiment_id, revision, control, variant)` used by both evaluation tools; keep evaluation ID deterministic `digest([_PAIR_VERSION, session_id, canonical_pair])`; if evaluation exists link evidence only if allowed.
- In `evaluate`: if evidence rows exist, validate every current experiment revision/state/scope/dataset/code/pair canonical match and call `verify_scope_snapshot` before `lock_run`/result publish; on violation set evaluation status `failed` with actionable reason and raise `ValueError`; if no evidence rows retain legacy behavior.
- Update research prompt instructions; ensure existing context minimal.
- Update `seed_session.py` to create/approve plans directly via `ResearchSessions` and model tool to submit planned pairs with explicit experiment refs (two experiments with variants window 5/window 9 or one plan per pair) so fixture remains valid.

- [ ] **Step 4: Run affected tests and fixture smoke**

Run: `cd quant-method/alphacrafter && /root/infra/alpha/.venv/bin/python -m unittest tests.test_research_session tests.test_tui_bridge tests.test_research_experiments -v`
Then: `/root/infra/alpha/.venv/bin/python report/tui/test/fixtures/seed_session.py /tmp/alphax-seed-smoke`
Expected: all PASS; seed prints valid session/store JSON.

- [ ] **Step 5: Commit**

```bash
git add quant-method/alphacrafter/alphax/research_session.py quant-method/alphacrafter/alphax/research_context.py quant-method/alphacrafter/tests/test_research_session.py quant-method/alphacrafter/tests/test_tui_bridge.py report/tui/test/fixtures/seed_session.py
git commit -m "feat(alphax): gate evaluations through approved research plans"
```

---

### Task 5: Bridge APIs and backend acceptance verification

**Files:**
- Modify: `quant-method/alphacrafter/alphax/tui_bridge.py`
- Modify: `quant-method/alphacrafter/tests/test_tui_bridge.py`
- Modify: `quant-method/alphacrafter/README.md` (brief Phase 1 feature/bridge note)

**Interfaces:**
- Adds bridge methods via `_METHODS`:
  - `list_experiments(params)` — optional `sessionId`, `query`, `planStatus`; returns summaries.
  - `get_experiment(params)` — `{experimentId}` → detail.
  - `approve_plan(params)` — `{experimentId, revision}` → detail.
  - `edit_plan(params)` — `{experimentId, baseRevision, patch}` → detail.
  - `reject_plan(params)` — `{experimentId, revision}` → detail.
  - `reproduce_experiment(params)` — `{experimentId, targetSessionId?}` → child detail.
  - `compare_experiments(params)` — `{experimentIds}` → compare result.
- All return structured `invalid_argument`/`busy`/`invalid_state` errors; reject mutations while turn running.

- [ ] **Step 1: Write failing bridge protocol tests**

In `test_tui_bridge.py`:
- Agent turn proposes plan → `list_experiments` shows awaiting; `get_experiment` returns protocol/checks; `approve_plan` works; `edit_plan` creates revision 2 awaiting; `reject_plan` works; `reproduce_experiment` returns awaiting child with parent; `compare_experiments` returns diff.
- Invalid/missing params return structured errors; mutations while running return `busy`; unknown experiment returns actionable error.
- End-to-end: propose → approve → planned evaluation submit → start_evaluation/retry_evaluation → evidence/primary metric visible via get_experiment; stale/edit before evaluation run returns `evaluation_failed`/error and no metrics.
- Existing bridge tests still pass after helper updates; JSONL stdout remains pure.

- [ ] **Step 2: Run bridge tests and confirm failure**

Run: `cd quant-method/alphacrafter && /root/infra/alpha/.venv/bin/python -m unittest tests.test_tui_bridge -v`
Expected: FAIL on unknown bridge methods.

- [ ] **Step 3: Implement bridge methods and docs note**

- Add methods to `TuiBridge`, `_METHODS`, validation; check `self._running` for plan mutations; return updated experiment detail.
- Add brief note in `quant-method/alphacrafter/README.md` description/entry section (no full UI documentation yet; TUI plan handles user docs).

- [ ] **Step 4: Run backend acceptance**

Run:
```bash
cd /root/infra/alpha && make test-alphacrafter PYTHON=/root/infra/alpha/.venv/bin/python
```
Expected: all Python `alphacrafter` tests pass, including new experiment tests; `test-tui-bridge` passes.

- [ ] **Step 5: Commit**

```bash
git add quant-method/alphacrafter/alphax/tui_bridge.py quant-method/alphacrafter/tests/test_tui_bridge.py quant-method/alphacrafter/README.md
git commit -m "feat(alphax): expose experiment registry and plan APIs through TUI bridge"
```
