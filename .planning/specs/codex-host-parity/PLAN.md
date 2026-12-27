---
title: "Codex host parity: PLAN"
status: FROZEN (2026-12-27; two independent reviewers, final verdict SHIP; gated by the conductor)
spec: codex-host-parity
design: .planning/specs/codex-host-parity/DESIGN.md
tier: advanced
base: b09dd90
ownership:
  T1: [tools/krun_env.py, tools/krun_git.py, tools/tests/krun_testkit.py, tools/tests/test_krun_env.py, tools/tests/test_krun_git.py, tools/tests/test_exec_safety.py, protocol/exec-safety.md]
  T2: [tools/ts_parse.py, tools/ts_graph.py, tools/graph_gen.py, tools/pyproject.toml, tools/uv.lock, tools/tests/test_ts_parse.py, tools/tests/test_ts_graph.py, tools/tests/test_graph_gen.py, tools/tests/fixtures/ts/map/]
  T3: [tools/report_readers.py, tools/pytest_plugin/, tools/gate_emit.py, tools/drift_gate.py, tools/kata_config.py, tools/tests/test_report_readers.py, tools/tests/test_gate_emit.py, tools/tests/test_drift_gate.py, tools/tests/test_kata_config.py, tools/tests/fixtures/reports/]
  T4: [tools/package_links.py, tools/mutation_run.py, tools/mutation_check.py, tools/tests/test_package_links.py, tools/tests/test_mutation_run.py, tools/tests/test_mutation_check.py, tools/lockfiles.py, tools/tests/test_lockfiles.py]
  T5: [tools/kata_restore.py, tools/kata_host_settings.py, tools/kata_handoff_break.py, adapters/claude/hooks/kata-sessionstart.py, tools/tests/test_kata_restore.py, tools/tests/test_kata_host_settings.py, tools/tests/test_kata_handoff_break.py, tools/tests/test_claude_hooks.py, tools/tests/test_backcompat_codex_parity.py, tools/tests/fixtures/codex_parity/]
  T6: [tools/krun_record.py, tools/krun_plan.py, tools/tests/krun_runkit.py, tools/tests/test_krun_record.py, tools/tests/test_krun_plan.py, tools/tests/test_krun_questions.py]
  T7: [tools/krun_sandbox.py, tools/tests/test_krun_sandbox.py]
  T8: [tools/codex_session.py, tools/krun_process.py, tools/krun_launch.py, tools/krun_pushblock.py, tools/tests/test_codex_session.py, tools/tests/test_krun_process.py, tools/tests/test_krun_pushblock.py]
  T9: [tools/kata_dispatch.py, tools/kata_roles.py, tools/tests/test_kata_dispatch.py, tools/tests/test_kata_roles.py]
  T10: [tools/ts_surface.py, tools/contract_edges.py, tools/contract_gate.py, tools/tests/test_ts_surface.py, tools/tests/test_contract_edges.py, tools/tests/test_contract_gate.py, tools/tests/fixtures/ts/contracts/]
  T11: [tools/krun_worktree.py, tools/tests/test_krun_worktree.py]
  T12: [tools/krun_fingerprint.py, tools/tests/test_krun_fingerprint.py]
  T13: [tools/krun_hooks.py, tools/tests/test_krun_hooks.py]
  T14: [tools/krun_packages.py, tools/tests/test_krun_packages.py]
  T15: [tools/install_set.py, tools/tests/test_install_set.py, adapters/codex/BINDINGS.md, adapters/codex/README.md, adapters/codex/hooks.snippet.json, adapters/codex/hooks/kata-sessionstart.py, adapters/codex/hooks/kata-precompact.py, tools/tests/test_codex_hooks.py]
  T16: [tools/krun_checks.py, tools/tests/test_krun_checks.py]
  T17: [tools/krun_sweep.py, tools/krun_resume.py, tools/tests/test_krun_sweep.py, tools/tests/test_krun_resume.py]
  T18: [tools/kata_install.py, install.sh, install.ps1, update.sh, update.ps1, uninstall.sh, uninstall.ps1, tools/tests/test_kata_install.py, tools/tests/test_install_cli_headless.py, tools/tests/test_install_update.py, tools/tests/test_install_banner_commands.py, tools/tests/test_next_steps_banner.py, tools/tests/test_update_scripts.py]
  T19: [tools/krun_commit.py, tools/tests/test_krun_commit.py]
  T20: [tools/krun.py, tools/tests/test_krun.py, tools/tests/test_codex_bindings.py]
  T21: [protocol/state.md, protocol/handoff.md, protocol/observability.md, protocol/graph.md, protocol/config.md, tools/validate_skills.py, docs/SETUP.md, docs/DESIGN.md, docs/platforms/codex-cli.md, README.md, AGENTS.md, CONTEXT.md, adapters/claude/README.md, tools/tests/test_text_docs.py]
  T22: [skills/coordinate/kata-orchestrate/SKILL.md, skills/coordinate/kata-worktree/SKILL.md, tools/tests/test_text_conductor.py]
  T23: [skills/evaluate/kata-evaluate/SKILL.md, skills/evaluate/kata-report/SKILL.md, modules/closeout/kata-closeout/SKILL.md, modules/closeout/resources/closeout-report.template.html, modules/closeout/kata-understand/SKILL.md, skills/handoff/kata-defer/SKILL.md, skills/handoff/kata-handoff/SKILL.md, tools/tests/test_text_closeout.py]
  T24: [skills/coordinate/kata-loop/SKILL.md, modules/initiation/kata-initiate/SKILL.md, skills/coordinate/kata-readiness/SKILL.md, skills/handoff/kata-orient/SKILL.md, skills/coordinate/kata-sprint/SKILL.md, skills/coordinate/kata-bootstrap/SKILL.md, skills/execute/kata-tdd/SKILL.md, skills/plan/kata-plan/RUBRIC.md, skills/plan/kata-graph/SKILL.md, skills/execute/kata-lang-profile/resources/typescript-javascript.md, skills/coordinate/kata-gitops/SKILL.md, tools/tests/test_text_lifecycle.py]
  T25: [tools/tests/test_krun_flow.py]
  T26: [tools/krun_start.py, tools/tests/test_krun_start.py]
waves:
  wave1: [T1, T2, T3, T4, T5]
  wave2: [T6, T7, T8, T9, T10]
  wave3: [T11, T12, T13, T14, T15]
  wave4: [T16, T17, T18]
  wave5: [T19, T21, T26]
  wave6: [T20]
  wave7: [T22, T23, T24, T25]
depends_on:
  T1: []
  T2: []
  T3: []
  T4: []
  T5: []
  T6: [T1]
  T7: [T1]
  T8: [T1]
  T9: [T1]
  T10: [T1, T2]
  T11: [T4, T6, T8]
  T12: [T6]
  T13: [T6, T7]
  T14: [T4, T6, T7]
  T15: [T1, T2, T5]
  T16: [T3, T4, T6, T7, T11, T12, T13, T14]
  T17: [T6, T8, T11, T12]
  T18: [T5, T15]
  T19: [T12, T13, T16]
  T20: [T8, T14, T15, T16, T17, T18, T19, T26]
  T21: [T2, T3, T10, T15, T18]
  T22: [T10, T20, T21]
  T23: [T20, T21]
  T24: [T20, T21]
  T25: [T20]
  T26: [T10, T11, T13, T14, T16]
estimate:
  T1: 110
  T2: 95
  T3: 85
  T4: 85
  T5: 100
  T6: 100
  T7: 60
  T8: 80
  T9: 50
  T10: 75
  T11: 105
  T12: 85
  T13: 90
  T14: 95
  T15: 75
  T16: 110
  T17: 95
  T18: 95
  T19: 100
  T20: 100
  T21: 75
  T22: 110
  T23: 90
  T24: 90
  T25: 85
  T26: 85
tags:
  - kata/plan
  - codex-host-parity
---

# Codex host parity: execution plan

**Goal.** Build [`DESIGN.md`](./DESIGN.md) (L1 to L48) completely and wired end to end, so that Kata works on the Codex CLI and in the
Codex app as it does on Claude Code. The design is frozen, with the amendments of its section 13. Every text marked `>` in a task is a verbatim quote from it.

**How it is built.** Claude Code conducts and uses its own native workers. The new command `krun` is what the build produces. It does not
run this build.

## 1. Rules for every task

1. Read `protocol/prime-directives.md`, then `read_first`. A lock number means the full lock text in DESIGN section 3. The quotes here
   are the parts most often got wrong, not a replacement for the lock.
2. Touch only your owned files. If you need a change elsewhere, or the design seems contradictory, stop and report it. Never decide it.
3. Do not commit, merge, switch branches, push, install or download. The conductor commits.
4. Test first: write the failing test, see it fail, then write the code. Test names start with the acceptance id in lower case, for
   example `test_a3_1_foreign_file_is_refused`. Plant a break in each decision branch and check that a test fails.
5. All new tooling is Python (L48), flat in `tools/`. Standard library plus what `tools/pyproject.toml` already names. No `shell=True`.
   Prefer the simplest code that satisfies the lock. CI runs `uvx ruff check .` in `tools/`. `ruff` is not available here, so it first runs in CI.
   Follow its active rules (`tools/pyproject.toml`): Python 3.12, sorted imports (`I`), no unused import or name and no undefined name (`F`),
   pycodestyle errors and warnings (`E`, `W`: no trailing space, one statement per line, imports at the top, no bare `except`). Long lines (`E501`) are allowed.
6. JSON files use `sort_keys=True`, two-space indent and a final newline, through `atomic_write_text` (`tools/fs_atomic.py:46`). Sort before you
   write. Clocks and tokens come from `Deps`.
7. New tests create repositories with `git init -b main` and set `user.name` and `user.email` in the repository, so they never depend on
   the machine's Git settings. No test uses the network, a model or a real home folder.
8. CI also runs the suite on Linux and Windows. A test that needs POSIX tools, symbolic links or a POSIX shell skips on Windows with the
   reason "Windows unverified"; its logic is still tested there with `os_name` and fakes. Imports must work on every system (`fcntl`, `msvcrt`).
   No personal paths, names or addresses in any file. This repository is public.
9. `$KATA_VENV` is the existing tool environment (Python 3.13, parser already installed). The brief gives its value. Tests that start the
   real `codex sandbox` carry `@pytest.mark.codex_local` and skip with the reason "codex program not found" when it is not on `PATH`.
   The sandbox lets a program write in every temporary folder. So a `codex_local` test that expects a refused write makes its folders in this repository's ignored `.kata/`, not in `tmp_path`, and removes them.
10. Report: files changed, the verify command with its counts, planted breaks tried, and anything not done. "Done" without counts is not done.

## 2. Shared interfaces

These are fixed. The named task builds them and later tasks code against them. Keyword arguments with defaults may be added; nothing here may
be renamed or removed without asking the conductor. L5, L18, L21 and L32 give the JSON shapes.

```python
# krun_env.py (T1). Imports no other krun module.
@dataclass(frozen=True)
class Completed:  argv: tuple[str, ...]; exit: int; out: str; err: str; timed_out: bool = False
@dataclass(frozen=True)
class Problem:    code: str; message: str; items: tuple[str, ...] = ()
class Refusal(Exception):    # (code, message, items=(), *, exit=2). exit=4 only from krun_git.prove_writable
class Question(Exception):   # (code, text, options=(), items=()). Leaves with exit 3
@dataclass(frozen=True)
class OpResult:   data: dict; exit: int = 0; notes: tuple[str, ...] = ()      # exit 0, 1 or 5
@dataclass(frozen=True)
class Deps:       # every field has a real default; DEFAULT_DEPS = Deps()
    run: Callable[..., Completed]; now: Callable[[], datetime]; token: Callable[[int], str]   # token(n) -> n hex characters
    fault: Callable[[str], None]; temp_dirs: tuple[Path, ...]; environ: Mapping[str, str]; os_name: str; home: Path; install_root: Path; sleep: Callable[[float], None]
FAULT_POINTS = ("run-folder-made", "start-result-saved", "item-planned", "item-created", "check-recorded", "commit-made", "merge-started", "merge-made", "remove-started", "record-saved")
REBUILDABLE_DIRS; def is_rebuildable(rel, root, *, ignored, declared=None, extra=()) -> bool          # the L20 list, one copy
def run(argv, *, cwd, env, timeout, stdin=None) -> Completed
def group_kwargs(os_name) -> dict;  def stop_group(proc, os_name) -> None
def contained(root, rel, links=()) -> Path
def read_in(root, rel) -> bytes;  def write_in(root, rel, data, *, new=False) -> None;  def remove_in(root, rel) -> None   # L33: follow no link at any level
def own_environment(repo, record=None, *, environ=os.environ) -> ContextManager[None]     # L12 "Imported helpers"; restores the old values on exit
def operator_environ(environ=os.environ) -> dict[str, str]     # as before own_environment, without any GIT_*. Checks and hooks start from this
def outside_folder(repo, run_id, kind, deps) -> Path     # <install-root>/<kind>/<repo-key>/<run-id>; kind "packages" | "checks". Refusal when inside the project or a temporary folder, links resolved (L28)
def program_path(record) -> str;  def find_program(name, record) -> str      # Refusal when missing or inside the project
def check_env(record, root, runner) -> dict[str, str];  def source_folders(root) -> list[str]
def wrap(command, cwd=None, os_name=os.name) -> list[str]     # text -> /bin/sh -c; cwd wrapper of L22

# krun_git.py (T1)
def git(repo, *args, worktree=None, env=None, check=True) -> Completed       # check=True: Refusal("git-failed") on non-zero
def hook_argv(repo, worktree, hooks_dir, name, args) -> list[str]             # L26: no --literal-pathspecs, only core.hooksPath set
def common_dir(repo) -> Path;  def refs(repo) -> dict[str, str]
def worktrees(repo) -> dict[str, dict]     # path -> {"branch", "head", "prunable"}
def match_worktree(repo, path, branch) -> None;  def scan_nested(worktree, base_submodules=()) -> None      # both raise Refusal
def submodule_files(worktree, submodules) -> list[str];  def vet_settings(repo, worktree) -> list[Problem]
def setting(repo, name) -> str | None      # this and vet_settings ignore scope "command", which holds Kata's own options
def prove_writable(repo, token) -> None    # refs/kata/preflight-<4 hex>

# krun_record.py (T6)
@dataclass
class Run:  repo: Path; common: Path; dir: Path; record: dict; deps: Deps;  def save(self) -> None
class BadMove(Refusal)
def open_run(repo, run_id, session, *, write, op="", deps=DEFAULT_DEPS) -> ContextManager[Run]
def create_run(repo, record, session, *, deps=DEFAULT_DEPS) -> ContextManager[Run]      # folder and record, then lock (L6); used by begin
def config(run) -> dict                    # <run>/inputs/kata.config. The only way an operation reads kata.config after begin
def move(run, task, new_state, *, attempt=None) -> None
def plan_item(run, type, name, why) -> int;  def set_item(run, item_id, state, why=None) -> None
def log_action(run, op, args, files, exit, commit=None) -> None
def add_result(run, result: dict, log: str) -> int;  def results(run) -> list[dict]
def open_fingerprints(run) -> list[dict];  def require_open_for_work(run) -> None      # Refusal while a run question is open, attended
def record_choice(run, plan, *, kind, name, scope, answer, reason=None, shown=None) -> None
def session_id(host, environ) -> str | None;  def locks(repo) -> list[dict];  def move_lock(run, session) -> None;  def release_lock(run) -> None
def newest_run(repo) -> Path | None      # ignores a folder with no session, no item and no lock

# krun_plan.py (T6)
@dataclass(frozen=True)
class Plan:  path: str; commit: str | None; sha256: str; tasks: tuple[str, ...]; ownership: dict; depends_on: dict
             builds_against: dict; verify: dict; build_outputs: dict; fixes_tests: dict; installs: frozenset[str]
def load_plan(repo, commit, path) -> Plan;  def parse_plan(text, path, commit=None) -> Plan

# T7, T8
krun_sandbox.confined(run, kind, root, argv, env, timeout, *, profile=None, deps=DEFAULT_DEPS) -> Completed      # kind: "hooks" | "checks"
krun_sandbox.prove(run, root, profile, *, deps=DEFAULT_DEPS) -> Proof                        # Proof(ok, reasons)
krun_sandbox.ensure_proved(run, root, kind) -> str                                           # returns the profile used
codex_session.read_session(session_id, codex_home) -> SessionInfo   # SessionInfo(originator, approval_policy, approval_reviewer, sandbox_mode, surface)
codex_session.approval_status(chosen, attended, info) -> tuple[str, list[Problem]]           # "matches" | "operator-stated"
krun_process.can_inspect() -> bool;  krun_process.find_users(worktree, launched) -> list[Process]     # Process(pid, started_at, command, why)
krun_process.stop_status(worktree, *, turn_ended, launched) -> tuple[str, list[Process]]     # "confirmed" | "unconfirmed"
krun_pushblock.install(repo, run_id) -> dict;  .prove(repo, worktree) -> bool   # real hook run, only in begin
krun_pushblock.verify(repo, state) -> str  # setting and hash only, starts no hook;  .remove(repo, state) -> str

# T11 to T19, T26
krun_worktree.create_integration(run) -> Path;  krun_worktree.throwaway(run, name, commit) -> ContextManager[Path]
krun_worktree.remove(run, item) -> Removal                                                   # Removal(removed, why, size)
krun_fingerprint.take(run, role) -> int;  .compare(run, n) -> Comparison;  .restore_evidence(run, n) -> None
krun_fingerprint.measure_main(repo) -> MainState;  .copy_main(run, state) -> None;  .compare_main(run) -> Difference      # Difference(files, sha256)
krun_fingerprint.compare_inputs(run) -> Difference;  .accept_main(run, shown) -> None;  .accept_inputs(run, shown) -> None      # op_choice imports them inside the function
krun_hooks.run_hooks(run, worktree, tree, message_file, *, attempt=None) -> HookResult;  .test_hooks(run, plan, worktree) -> list[dict]
krun_hooks.save_hooks(run) -> dict                                                           # copies to <run>/hooks/, returns "hooksAtStart"
krun_hooks.changed_hooks(run, worktree, plan, task) -> list[str];  .plan_conflicts(run, plan) -> list[str]      # hook-folder files a plan may not give to a task
krun_packages.import_origins(run, root, env, *, deps=DEFAULT_DEPS) -> list[Problem]
krun_checks.run_check(run, level, *, task=None, fingerprint=None, root=None, select=None) -> CheckResult      # fields as in L21; root is required for "starting"
krun_checks.prepared(run, name, commit) -> ContextManager[Path]      # throwaway with links, sandbox proved. Used by T16 and T26
krun_checks.judge(level, task, report, exits, start, choices, plan, history) -> tuple[str, list[str]]
krun_resume.classify(record, git) -> dict[str, TaskState]
install_set.build(source, commit, platform, tools_python, install_root) -> Path;  .verify(set_path) -> list[Problem]
install_set.check_host_files(platform, host_dir, set_path) -> list[Finding];  .record_host_files(platform, host_dir, set_path) -> None

# T2, T3, T4, T10
ts_parse.parse(data, suffix);  ts_parse.ParserMissing;  ts_graph.extract_symbols(data, rel) -> list[dict]
ts_graph.Resolver(files, tsconfigs).resolve(spec, from_rel) -> str | None;  ts_graph.imports(data, rel) -> list[str]
ts_surface.surface_items(contract_root) -> list[str]
report_readers.read(kind, path, root) -> {"tests", "passed", "failed", "skipped"};  .skip_pattern(names) -> str
report_readers.invocations(runner, report_path, skips=()) -> list[Call]                      # Call(argv: list[str] | str, env: dict[str, str], report: Path)
report_readers.merge(reports) -> dict;  .ReportError
package_links.link_tree(source_root, target_root, skip=()) -> dict[str, str];  .unlink_tree(target_root, links) -> None
lockfiles.check_lock(name, text, workspace, registries) -> list[str];  .hosts(name, text) -> list[str];  .uv_indexes(text) -> list[str]
lockfiles.check_manager(package_json, name, version) -> list[str];  .check_npmrc(text) -> list[str];  .check_requirements(text) -> list[str]   # what is refused, by name
kata_handoff_break.find_handoff(base) -> str | None                                          # a path, or "<branch>:<path>"
```

**Fingerprint file** (T12 writes it; T11, T16, T17 and T19 read only `id`, `role`, `state` and `commit`). `compare` is read-only. Only `op_fingerprint --compare`, `op_verdict`
and `op_resume` in a new session set `state`:

> {"id": 3, "role": "evaluator", "state": "open|matched|void", "takenAt": "ISO-8601", "commit": "sha",

`parts` holds `integration`, `evidence`, `inputs`, `main` and `kept` as L18 shows.

**Git started by imported helpers (B-B1).** `krun.py` enters `own_environment` before it calls an operation, so every helper below runs with hooks, file monitor and `GIT_*` neutral. No helper changes.

| Helper | Starts Git | Used from `krun` | Solution |
|---|---|---|---|
| `kata_trail.snapshot_board` | yes, writes a reference | T11, T15 (compaction hook) | `own_environment`; the hook enters it itself |
| `git_guard.protected_branches` | yes, reads | T19 | `own_environment`, always with `<main>` as folder |
| `footprint` | some functions | `manifest` only | changed files come from `krun_git` |
| `run_result` | `resolve_head_sha` | `build_result`, `write_result` only | the commit comes from the record |
| `gate_emit.emit_gate_artifacts` | through `footprint` | never | T16 writes the same shapes itself |
| `contract_edges`, `kata_restore` | `kata_restore` only | `invalidation_set`, `surface_hash`; `plan_status`, `assert_frozen` | those functions start no process |
| `contract_gate` | listing and scan | `find_test_files` only | it takes a list of paths and starts no process |
| `delta_select`, `mutation_run` | yes | inside the sandbox only | L22 |
| `kata_telemetry` | yes | never | no import |

`test_exec_safety.py` (T1) checks the table: a `krun*.py` module imports from these modules only the named functions.

**Operations.** Each `krun` operation is a function `op_<name with underscores>(run, args) -> OpResult` in the module that owns its rule. `args`
is an `argparse.Namespace` with the option names of the L32 table. Only `krun.py` parses, prints, logs and turns exceptions
into exit codes. It logs from `data["commit"]` and `data["files"]`; an operation that commits or changes files sets both.

| Module | Operations | Task |
|---|---|---|
| `krun_record` | `question`, `answer`, `choice`, `save` | T6 |
| `krun_worktree` | `task-start`, `task-stopped`, `stop-check`, `integrate`, `restore-integration` | T11 |
| `krun_fingerprint` | `fingerprint` | T12 |
| `krun_packages` | `install-packages` | T14 |
| `krun_start` | `start-checks` | T26 |
| `krun_checks` | `integration-check`, `check`, `verdict`, `record-check` | T16 |
| `krun_sweep` | `register-copy`, `sweep`, `close`, `close-old` | T17 |
| `krun_resume` | `status`, `resume` | T17 |
| `krun_commit` | `task-commit`, `commit`, `record-commit` | T19 |
| `krun` | `verify-install`, `preflight`, `begin` | T20 |

## 3. Keeping the integration branch valid after every wave

The full suite checks the real tree, so four orderings matter.

1. **Execution registry.** `test_every_subprocess_sink_module_is_registered` fails as soon as a new `tools/*.py` calls `subprocess` without a row
   in `protocol/exec-safety.md`. T1 therefore writes all rows of L33 in wave 1 and owns the test. That file has no fingerprint, so no
   validator change is needed.
2. **Pinned protocol text.** `protocol/state.md`, `handoff.md`, `observability.md`, `graph.md` and their pins in `tools/validate_skills.py` change in one
   task (T21) and so in one merge. `protocol/config.md` has no fingerprint; its three pinned clauses stay word for word.
3. **Skill versions.** Each changed `SKILL.md` gets its new version in the same task and commit: T22, T23 and T24. The check compares with the
   fork point from the default branch, so one raise per skill is enough. No earlier wave touches a `SKILL.md`.
4. **README skill index.** The versions appear in a generated block of `README.md`, and the validator fails when it is stale. Three parallel tasks
   cannot each edit that file. T21 owns its prose. The block between the `SKILL-INDEX` markers is generated output: after merging wave 7 and
   **before** the wave check, the conductor runs, in the integration worktree,
   `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run python validate_skills.py --write` and commits only
   that block. The same applies to a later fix that raises a version. Until then T22 to T24 check themselves with `--only <skill>`, and their
   verify commands leave the README test out.

**Wave check (conductor, integration worktree), after every wave:**

```sh
env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider
env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run python validate_skills.py
```

Neither uses the `GIT_CONFIG_*` override. T5 fixes the fixture that needed it, in wave 1. Expected: 0 failed, and the 4,662 baseline tests still pass
except those listed in section 7. Skipped: 2, plus `codex_local` tests when `codex` is not on `PATH`, plus A11.8 when
`KATA_VITEST_PROJECT` is unset.

**Final gate:** the same two commands on macOS with the folder of the installed Codex program on `PATH` and `KATA_VITEST_PROJECT` set, so that only the 2
baseline skips remain. Then a fresh evaluator, the red-team review, and section 9. `ruff` is reported as not run.

## 4. Tasks

### Wave 1

#### T1: Process, path and Git foundation
- **owns:** see front matter. **estimate:** 110. **depends_on:** none
- **read_first:** DESIGN 3 L12 (all of it, with the guard and "Imported helpers"), L13, L20, L22 (last paragraph), L23, L25, L26 (environment of a hook), L19 (throwaway folder), L28 (package folder), L29 (first two bullets), L31, L33; L38's table; section 9; `tools/tests/test_exec_safety.py`; `protocol/exec-safety.md`; `tools/graph_gen.py:268`
- **action:**
  1. `krun_env.py`: everything listed for it in section 2. `Refusal` and `Question` follow DESIGN section 10. `run` starts a process group and on
     timeout calls `stop_group`. `group_kwargs` and `stop_group` follow the L38 table for both systems. `check_env` sets the L23 table and
     removes the variables L23 names. Its `source_folders` uses the discovery at `tools/graph_gen.py:268` plus the folder of each `pyproject.toml` (L29). It
     does not set `PYTEST_DISABLE_PLUGIN_AUTOLOAD`.
     > removes inherited `GIT_*`, `PYTEST_ADDOPTS`, `UV_*`, `VIRTUAL_ENV`, `PYTHONHOME`, `PYTHONPATH` and `PYTHONSTARTUP`
  2. `program_path` and `find_program` (L31). Extra folders come from `record["programDirs"]`.
     > drops relative entries and any entry that leads, after resolving links, into the project, its worktrees or `.kata`
  3. The L20 list as `REBUILDABLE_DIRS` and `is_rebuildable`:
     > The rebuildable list is fixed in code: `node_modules`; a folder holding `pyvenv.cfg`; `__pycache__`; the tool caches `.pytest_cache`, `.ruff_cache`, `.mypy_cache`; and `dist`, `build`, `coverage`, `.next` when Git ignores them.
  4. `krun_git.py` (L12, L13, L25). The fixed options, exactly:
     > `-c core.hooksPath=<common>/kata/empty-hooks -c core.quotepath=off -c color.ui=false -c log.follow=false -c log.showSignature=false -c status.showUntrackedFiles=all -c core.fsmonitor=false --no-pager`
     > passes `--literal-pathspecs`, so that a name such as `pages/[id].tsx` never matches another file;
     > `<id>` is the entry of `<common>/worktrees/` whose `gitdir` file names the recorded path.
     Tested while planning: status, diff, ls-files, add, write-tree, commit, merge, restore, reset and `hook run` all work in the `--git-dir`/`--work-tree` form when started in the worktree. `git worktree add` and `remove`
     run from `<common>`'s repository instead.
     `git` adds the comparison options itself. `prove_writable` raises `Refusal(..., exit=4)`. `vet_settings` allows only the LFS commands L25 lists.
     > a scan without Git for any other `.git` below the top folder
  5. `own_environment` and `operator_environ` (L12), `outside_folder` (L28; `install_root` defaults to the folder above the running set's `sets/`), `hook_argv`, and `read_in`, `write_in`, `remove_in` (L33). On POSIX open each folder with `dir_fd` and `O_NOFOLLOW`. Windows has neither, so check each level for links and reparse points before opening.
     > They open one folder level at a time and follow no link at any level.
  6. `protocol/exec-safety.md`: one row per site of L33 with input, trust domain and guard: `krun_env.run`, `krun_env.stop_group`, `krun_git.git`,
     `krun_process`, `krun_launch`, `install_set.build`, the runner call in `gate_emit`, the listing in `contract_gate`. Keep every existing row and clause.
  7. `test_exec_safety.py`: add the two L33 checks and the import check of section 2, and scan `tools/pytest_plugin/*.py` too. All must pass while a listed module does not exist yet. Match
     forbidden Git words as whole arguments, so `pre-push` is allowed.
     > `subprocess` is imported in `krun*.py` only by `krun_env`, `krun_git`, `krun_process` and `krun_launch`; and no `krun*.py` contains a `push`, `fetch`, `reset --hard`, `branch -D` or `worktree prune` argument
  8. `krun_testkit.py`: `make_repo(tmp_path)`, `make_deps(**overrides)` with a fixed clock and counting tokens, and `fake_codex(folder)`, a script that
     drops the sandbox arguments up to `--` and runs the rest, as DESIGN section 7 describes. For the probe of L22 it runs nothing and prints a fixed passing result, or a failing one when asked, so no test writes outside or uses the network.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_env.py tests/test_krun_git.py tests/test_exec_safety.py`
- **acceptance_criteria:**
  - A3.12 (scan half): a nested `.git` file or folder is refused by name before any Git call; a submodule of the base commit is not.
  - A3.13: a rewritten `.git` pointer in a worktree is refused, and no Git command runs against the other repository. The pointer is also swapped after `match_worktree`: the next calls still use the right repository.
  - B-B1: with a planted `reference-transaction` hook, `kata_trail.snapshot_board` inside `own_environment` does not start it; outside, it does (that proves the test). The process environment is the old one afterwards.
  - B-B7: with `pages/[id].tsx` and `pages/d.tsx` both changed, adding the first stages only the first.
  - B-B8: with a linked `.kata`, `read_in`, `write_in` and `remove_in` refuse and the link's target is untouched.
  - R-N1: inside `own_environment`, `check_env` and `operator_environ` hold no `GIT_*` and the operator's own `PATH`. `outside_folder` refuses an install root in `<main>`, `<common>`, a worktree or a temporary folder (the list comes from `Deps.temp_dirs`, so that tests can run in `tmp_path`; its default holds, with links resolved, every temporary folder a sandboxed worker can write in, at least `/tmp`, `$TMPDIR` and `tempfile.gettempdir()`), and accepts one in a home folder that is itself a repository.
  - `check_env` uses `packages.python` when it is set, otherwise the project's own environment.
  - A3.14: a custom filter, a merge driver, an fsmonitor program, a settings hook and a project signing program are each refused by name; the standard LFS
    commands are accepted.
  - A timeout stops a real grandchild process, and `timed_out` is true. The Windows commands are checked with a fake.
  - Negative: `contained` does not accept an absolute path, `..`, or a link that leaves the root, except a recorded package link. `git` never runs with
    project hooks on. The `shell=True` list at `tools/tests/test_exec_safety.py:33` is unchanged (BC-11).
- **STRIDE:** S: a fake `git` in a project folder; built search path. T: rewritten pointer, filters, links; refused. R: the caller logs every call (T6). I: errors name files,
  never contents. D: every call has a timeout. E: project code through settings or hooks; vetted, hooks off.
- **risk:** every later task runs Git through this file. A missed setting lets worker code run outside the sandbox.

#### T2: TypeScript in the code map, and the parser pin
- **owns:** see front matter. **estimate:** 95. **depends_on:** none
- **read_first:** DESIGN 3 L40, L41, L48; section 5 BC-2, BC-15; `tools/graph_gen.py:35-200`, `:337-460`, `:509-760`; `tools/footprint.py:82`; `protocol/graph.md`
- **action:**
  1. `ts_parse.py` and `ts_graph.py` as in section 2. `ts_graph.imports` returns every raw specifier, including re-exports, for T10.
     > `ts_parse.parse(data, suffix)` uses the TSX grammar for `.tsx` and the TypeScript grammar for `.ts`, `.mts`, `.cts`.
     > It never returns an empty map.
     > in order: relative paths with `.ts`, `.tsx`, `.mts`, `.cts`, `.d.ts`; folder `index` files; `./x.js` to `x.ts` or `x.tsx` and `.mjs` to `.mts` when the JavaScript file does not exist; `tsconfig.json` `paths` and `baseUrl`, following `extends` inside the repository
  2. `graph_gen.py`: TypeScript files join the graph, `.kata` joins `_SKIP_DIRS`, the three meta fields of L41. Load the TypeScript grammar only when such files exist.
     Keep the order of Python nodes and edges. An incremental build (`prev`) reuses TypeScript nodes too.
     > The three fields are written only when non-empty, sorted.
     > References never cross from Python to TypeScript or back.
  3. `pyproject.toml`: add `"tree-sitter-typescript==0.23.2"` to `dependencies` and the marker `codex_local: needs the Codex program, no model or account`.
  4. `uv.lock` without network. Tested while planning: `uv lock --offline` alone fails, because the metadata of the other platforms' wheels is not cached. This works:
     - In a scratch folder outside the repository, write a `pyproject.toml` with `requires-python = ">=3.12"`, the one dependency `tree-sitter-typescript==0.23.2`, and a
       `[[tool.uv.dependency-metadata]]` table for it: `version = "0.23.2"`, `requires-dist = ["tree-sitter~=0.23; extra == 'core'"]`,
       `requires-python = ">=3.9"`, `provides-extra = ["core"]`. Run `uv lock --offline --python "$KATA_VENV/bin/python"` there.
     - Copy only the `[[package]]` block of `tree-sitter-typescript` into `tools/uv.lock`, after `tree-sitter-python`. In the `kata-tools` block add
       `{ name = "tree-sitter-typescript" }` to `dependencies` and `{ name = "tree-sitter-typescript", specifier = "==0.23.2" }` to `requires-dist`, each after
       `tree-sitter-python`. Copy no `[manifest]` part and keep the file's `revision`.
     - `uv lock --check --offline --python "$KATA_VENV/bin/python"` in `tools/` must report 16 packages and exit 0. The block must contain the checksum in
       `kata.dependencies.json`. If the scratch step cannot read the cached index, report `uv.lock` as **not updated** with the error. Do not write checksums by hand
       and do not go online.
  5. Sample projects in `tools/tests/fixtures/ts/map/`: TypeScript only, and mixed with Python.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_ts_parse.py tests/test_ts_graph.py tests/test_graph_gen.py && env -C tools uv lock --check --offline --python "$KATA_VENV/bin/python"`
- **acceptance_criteria:**
  - A11.1: symbols, imports, aliases, `.js` specifiers, re-exports, `.d.ts`, a parse failure listed in `meta.unparsedFiles`, and a missing parser that exits non-zero and names the package.
  - A11.2: one graph for a mixed repository, with no edge between the languages.
  - Existing `test_graph_gen.py` cases pass unmodified (BC-2).
  - Negative: a repository without TypeScript never imports `tree_sitter_typescript` and gets none of the three new fields.
- **STRIDE:** S: none, no identity. T: a hostile source file is only parsed, never run. R: none. I: none. D: a file that cannot be parsed is listed, not fatal. E: `extends` and `paths` that
  leave the repository are ignored.
- **risk:** a change in Python node order alters every existing map and all readers of it.

#### T3: Test runners and their reports
- **owns:** see front matter. **estimate:** 85. **depends_on:** none
- **read_first:** DESIGN 3 L43; L24 "Skipped tests"; L20 (`rebuildable`); section 5 BC-1, BC-10; EVIDENCE P69; `tools/gate_emit.py`, `tools/run_result.py`, `tools/kata_config.py:66`, `tools/drift_gate.py:135`, `:237`
- **action:**
  1. `report_readers.py` with the functions of section 2. `invocations` returns the calls that L43 describes: report options added, the report path fixed, and with skips
     one call without the affected files plus one per affected file. `merge` combines them. `ReportError` covers missing, malformed, zero tests, and disagreement with the
     exit code. For pytest, `Call.env` holds the three variables of L43; `run_check` merges it over `check_env`.
     > For Vitest and Jest it is `<path>::` followed by `" > ".join(ancestorTitles + [title])` from the report. The report's own `fullName` joins with a space and is not used.
     > `-t '^(?! ?(?:<names>)$)'`. Each name is the id after `::`. In it, exactly the characters `\ ^ $ . * + ? ( ) [ ] { } | /` are escaped with a backslash, then each ` > ` becomes `(?: > | )`; several names are joined with `|`. Python's `re.escape` is not used, because it also escapes spaces.
     > A skipped id that still shows as passed or failed fails the check.
  2. `tools/pytest_plugin/kata_pytest_report.py`: writes the same shape as JSON and leaves out skipped tests in `pytest_collection_modifyitems`, by equal node id. The folder holds nothing else.
     > `PYTEST_ADDOPTS="-p kata_pytest_report"`, `KATA_PYTEST_REPORT` (the report path) and `KATA_PYTEST_SKIP` (a JSON list of ids). The plugin removes them from its own process at start
     > compared as whole ids. `--deselect` is not used, because it compares beginnings: `test_add` would also remove `test_add_more`.
  3. `kata_config.py`: validate `testRunners` and `rebuildable`. Bad values raise.
     > `kind` is `vitest`, `jest`, `pytest` or `other`. `vitest` and `jest` need a list.
  4. `gate_emit.py`: `emit_gate_artifacts(..., runners=None, root=None)` and `--runners <kata.config>`. On Claude Code, pytest results are read as today. Run declared runners
     without a shell and with a timeout.
     > `RESULT.json` keeps its fields and gains `"runners": [...]` only when runners were declared. `parsedCounts` is then true.
  5. `drift_gate.outcomes_from_report`; skipped tests are left out; the existing parser is unchanged.
  6. Sample reports in `tools/tests/fixtures/reports/`: Vitest and Jest, good, malformed, empty, disagreeing, duplicate names.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_report_readers.py tests/test_gate_emit.py tests/test_drift_gate.py tests/test_kata_config.py`
- **acceptance_criteria:**
  - A11.5: every sample gives the stated result, and the skip pattern is right for a plain name, a name inside `describe`, regex characters, `it.each` rows and several names.
  - A11.7 (Claude path): a sample project gated through `gate_emit --runners` gives counts per runner and in total.
  - A11.8: with `KATA_VITEST_PROJECT` set, a real run and a real skip of one test inside `describe`; its neighbours still run, including names with regex characters and `it.each` rows. Unset: skipped with a reason.
  - A-B8: skipping `test_add` still runs `test_add_more`; skipping `test_q[a]` still runs `test_q[ab]`; an id without its row removes nothing.
  - Exit 0 with a failed test fails the gate; so does non-zero with none.
  - Negative: with no `runners`, `RESULT.json` has no new key and the same bytes (BC-1). Existing `test_drift_gate.py` cases are unmodified (BC-10).
- **STRIDE:** S: a test can write a false report; the old report is deleted first and the exit code must agree. T: a report path outside `.kata/reports/` is not possible. R: the report is named in the
  result. I: names only. D: timeout per runner. E: runner commands are operator settings run as argument lists, or as today for text.
- **risk:** a wrong skip pattern leaves out a neighbour test and a broken build passes.

#### T4: Package links and mutation proofs
- **owns:** see front matter. **estimate:** 85. **depends_on:** none
- **read_first:** DESIGN 3 L28 (all; the installs themselves are T14), L29 (dependency changes), L23 (last two paragraphs), L29 (`run_named_test`); section 5 BC-9; `tools/mutation_run.py:62-256`, `:444-562`, `tools/mutation_check.py:60-124`
- **action:**
  1. `package_links.py`: `link_tree` and `unlink_tree`. Refuse a source that cannot be linked, naming the layout.
     > scoped names get a real `@scope` folder; `.bin` is a real folder of links; an entry that resolves to a package of the project itself links to the copy in the same worktree; every other entry links to its resolved target
  2. `mutation_run._make_sandbox`: under `KATA_COPY_ROOT` when set, with links from `KATA_PACKAGE_SOURCE`. Remove links without touching targets.
  3. `mutation_run._default_runner`:
     > replaces `PYTHONPATH` entries that lie in the project with the same folders of the copy
  4. `mutation_check.run_named_test` uses `KATA_CHECK_PYTHON -m pytest` when that variable is set. Keep the other arguments.
  5. A small `mutation_run.py --specs <json> --out <json>` entry that calls `prove_many`, so that T16 can run proofs inside the sandbox (reading 7 of section 11).
  6. `lockfiles.py`, pure functions over text for `package-lock.json`, `npm-shrinkwrap.json`, `pnpm-lock.yaml`, `yarn.lock` (classic and berry), `.npmrc` and exported requirements. An unknown format or version is refused.
     > Every entry must be a package archive from a registry with an integrity value. Allowed besides these are links to the project's own workspace packages and packages bundled inside a checked archive.
     > and any `.npmrc` value that contains `${`
     > An address must be `https`, lie below a registry in use, and have the registry's archive form `<registry>/<name>/-/<file>.tgz`.
     > If `packageManager` or `devEngines.packageManager` names anything but the installed manager and version, the install is refused
     > For pnpm it also copies `pnpm-workspace.yaml`. That file may hold only `packages`, `catalog` and `catalogs`; any other key is refused by name, because pnpm also reads settings from it.
     `check_manager` applies the last rule to pnpm and yarn; npm fetches no other version of itself (tested while planning). `uv_indexes` returns the indexes of `uv.lock` and refuses any that is not `https`.
     npm marks links with `link: true` and bundled packages with `inBundle: true`; version 1 npm lockfiles are refused. Yarn berry entries need a `checksum` and an `npm:` resolution; an archive address inside that resolution (`__archiveUrl`) must pass the address rule too; `workspace:` and yarn's own builtin patches are allowed.
  7. Build `node_modules` trees in `tmp_path`: the repository ignores that folder name.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_package_links.py tests/test_lockfiles.py tests/test_mutation_run.py tests/test_mutation_run_parallel.py tests/test_mutation_check.py`
- **acceptance_criteria:**
  - A11.6: workspace, scoped and `.bin` entries resolve as quoted, and a second call gives the same map.
  - A12.6 (link half): targets keep their content and count after `unlink_tree`.
  - Each lockfile format: a clean sample passes; a Git, folder, file, hashless and foreign-link entry is each refused by name. R-B2: `https://github.com/a/b.tgz`, the same on `gitlab.com` and `bitbucket.org` (there also in the `/-/` form with no such registry in use), a workspace pattern, package path or `importers` key with `..` or an absolute path, and an archive on a host that is no registry in use are refused, each with an integrity value. A `packageManager` line with another version is refused for pnpm and yarn. A `pnpm-workspace.yaml` with only the three allowed keys passes; one with any other key is refused by name. Each `.npmrc` key off the list, an `http` registry and `${` are refused. `-e ./x`, `../x`, `x @ https://...`, `git+...` and a line with no hash are refused.
  - A mutated copy imports the mutated module even when `PYTHONPATH` names the original project.
  - Negative: with the variables unset, commands, copies and the environment are the same as before, and existing cases are unmodified (BC-9).
- **STRIDE:** S: none. T: a link that leads outside the installed set; the recorded map lists each target. R: the map. I: none. D: a leftover copy; the caller records it. E: package code still runs only in a check; no install program of a dependency is allowed through.
- **risk:** if the import path is not re-rooted, every mutation proof reads as empty. A lockfile form that is not recognised must be refused, never passed.

#### T5: Claude Code side: base goldens, restore names, macOS hooks, handoff lookup
- **owns:** see front matter. **estimate:** 100. **depends_on:** none
- **read_first:** DESIGN 3 L23 (first sentence), L9 (last bullet and the prune rule), L17 (last part, session-start lookup), L44, L4 (first two sentences), L5 (`record.json`), L48; section 5; `tools/kata_restore.py:568-869`, `:877-1040`; `tools/kata_host_settings.py:69-176`, `:191-230`, `:532-587`; `tools/kata_handoff_break.py:133-165`; `adapters/claude/hooks/`
- **action:**
  1. **First, before any other edit**, record the goldens in `tools/tests/fixtures/codex_parity/` from the unchanged code and write `test_backcompat_codex_parity.py`: BC-1 (`gate_emit` artifacts with a fixed
     runner and time), BC-2 (digests of the graph built from `git archive b09dd90 tools`, unpacked in `tmp_path`, with a pinned `generatedAt`), BC-3 (surface hashes of
     the contract sources in the existing tests), BC-4 (digest of the source of `_link_or_copy`), BC-7 (rendered hook settings on Windows), BC-15 (over `git ls-files`, with an empty exception
     list). Files are digests or small texts, not whole graphs.
  2. `tools/tests/test_kata_restore.py:59`: `git init` gets `-b master`. One line, no behaviour change. L23 removes `GIT_*`, so the suite must pass without the override.
  3. `kata_restore.py` (L9):
     > `restore` and `cleanup_stale_task` gain `run_id: str | None = None`. With it, branches are `kata/<run-id>/task/<task>` and the integration branch is `kata/<run-id>/integration`; without it, today's names apply. The prune at `:819-829` is removed for both.
     A stale record is cleared for this task's own worktree only, with `git worktree remove <path>`.
  4. `kata_host_settings.py` (L44): `venv_python_rel(os_name=os.name)`, `render_snippet(..., os_name=os.name)`, and no bare-`python` fallback on install. A missing Python raises
     `HostSettingsError` before anything is written. Uninstall still works when that Python is gone: it renders with `venv_exists=True`.
     A worktree has no `tools/.venv`, so 25 existing cases break. Section 7 lists them and says how each gets a Python. Change nothing else in them.
     > prints the command that creates it: `uv sync --frozen --project "<home>/tools"`
     Add `platform="claude"|"codex"` to `apply_hooks_change`. For `codex`: settings file `$CODEX_HOME/hooks.json`, snippet `adapters/codex/hooks.snippet.json`, scripts and Python inside the given `<set>`, foreign
     entries kept, no status line. Test it with a made-up snippet; T15 writes the real one.
  5. `kata_handoff_break.find_handoff` and its use as the default of `--handoff` and in `kata-sessionstart.py`. Read `.git`, `commondir` and `record.json` as files. Start no
     process. Newest means the latest `sessions[0].from`, then the higher run id.
     > the newest run's integration worktree if it exists, otherwise that run's branch, otherwise `<main>/.planning/HANDOFF.md`
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_backcompat_codex_parity.py tests/test_kata_restore.py tests/test_kata_host_settings.py tests/test_kata_handoff_break.py tests/test_claude_hooks.py`
- **acceptance_criteria:**
  - A4.4 (restore half): with `run_id`, restore finds and renames run-id branches.
  - A9.1: on macOS, each hook is rendered, installed into a temporary folder, and run with its real command and a real payload. A9.2: a missing Python fails with the exact command.
  - A12.8 (restore half): a foreign stale worktree record survives.
  - Every test in `test_kata_restore.py` passes without the Git override, with only line 59 changed among existing cases (BC-8). The cleanup test at `:324` is unmodified.
  - `test_kata_host_settings.py` passes both in a folder with `tools/.venv` and in one without it.
  - Negative: hook output is byte-identical when no run record exists (BC-14), and no text rendered for macOS contains `Scripts/python.exe`.
- **STRIDE:** S: a hand-made run record can point the hook at another file; it only names a path. T: settings are backed up first, as today. R: the diff is shown first. I: the hook prints a path, never content.
  D: a hook never fails the session. E: hook commands use absolute paths.
- **risk:** goldens taken after an edit prove nothing. The conductor checks that they were made from the unchanged files.

### Wave 2

#### T6: Run record, lock, task states and the plan reader
- **owns:** see front matter. **estimate:** 100. **depends_on:** T1
- **read_first:** DESIGN 3 L2, L5, L6, L7, L8, L24 (limits on choices), L27 (limits on waivers), L32 (`question`, `answer`, `choice`, `save`); section 4; `tools/kata_restore.py:235-440` (front matter and frozen status)
- **action:**
  1. `krun_record.py`: section 2 and the four operations. `record.json` exactly as in L5. `config(run)` reads `<run>/inputs/kata.config` through `kata_config`. Run ids:
     > Run ids match `[a-z0-9][a-z0-9-]{2,60}` and are minted as `<yyyymmdd>-<slug>-<4 hex>`.
     The mutex is an operating-system file lock on `<common>/kata/mutex`, held for the whole call; a second call waits up to 60 seconds, then exits 2 naming the holder's operation. An exception leaves the record as last saved.
  2. The nine states, spelled exactly, and the L7 move table as data. Every other move raises `BadMove`. `parkedFrom` and the question id are kept.
     > `not-started`, `running`, `parked`, `unverified`, `verified-uncommitted`, `committed`, `merged-check-pending`, `merged-check-failed`, `merged-and-checked`
  3. Locks and sessions (L6):
     > A Codex run starts only if no other lock exists. A Claude Code run is refused only if a Codex lock exists.
     > The session id is `CODEX_THREAD_ID`, else `CODEX_SESSION_ID`, on Codex, and `CLAUDE_CODE_SESSION_ID` on Claude Code.
     > Age alone never releases a lock.
     > `begin` writes the run folder and the record first, then creates the lock, then writes `sessions[0]`.
     > It is not a run, and the next `begin` removes it.
     > except `resume` and `close-old`, which exist for that case. `status` is read-only and always answers.
  4. Questions (L2). `require_open_for_work` refuses while an attended run has an open question of scope `run`. Scope `task` parks the task. Its dependents wait because it is not checked.
  5. `record_choice` enforces the limits that need only the record and plan: a non-empty quoted answer; `skip-test` names a test that failed in the saved starting check (`reason: start`), or, attended only,
     one that failed in any stored result with `reason` `fix-limit` or `sandbox-refused`; a base id whose rows are parametrized is refused and the rows are listed; `skip-hook` with scope
     `run` or `commit:<task>#<n>`; `expect-fix` only during the starting check on Codex, for a named failing test that `fixes_tests` names; nothing new for skips, waivers and expect-fix after the first `task-start` of an unattended run.
     The plan is the one saved in `<run>/inputs/`, and its hash must match `startingCheck`. A later skip of an expected-to-fix test keeps both entries.
     > The conductor counts the fix rounds; the command stores the reason and does not check the count.
     `accept-inputs` calls `krun_fingerprint.accept_inputs` and `accept-main-change` calls `accept_main`, both imported inside the function, with `--shown` (T12 builds them; use a stand-in in the tests). Files in `<main>` are read with `read_in`.
  6. `krun_plan.py` (L8), reading with `git show`. `parse_plan` is for the frozen plan in `<main>` at `start-checks` only. Unknown task names, a `verify` entry with neither or both of `runner` and `command`, and overlapping ownership raise.
     > `verify` is required for every task when Codex builds.
  7. `krun_runkit.py`: `make_run(tmp_path, tasks=..., host="codex", **record)` returning a repository, a frozen plan commit and an open `Run`.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_record.py tests/test_krun_plan.py tests/test_krun_questions.py`
- **acceptance_criteria:**
  - A4.3 (record half): another session is refused; `move_lock` changes the owner.
  - A4.6: every allowed move of L7 works and one refused move from each state raises `BadMove`.
  - A5.1 (guard half): with a run question open in an attended run, `require_open_for_work` refuses.
  - A3.17 (record half): an empty answer, a second hook under one waiver, and a waiver during unattended work are refused.
  - B-M4: two starts at once leave one lock and one run folder; the loser removed only its own. A stop at `run-folder-made` leaves a folder that `newest_run` ignores and the next start removes; a real run folder is never removed.
  - A-B7: a later skip is refused without a stored failure, without a reason, for another test, and when unattended.
  - `resume` and `close-old` work from another session; every other state-changing operation is refused there.
  - A crash between two saves leaves a readable record. Two processes cannot both hold the mutex.
  - Negative: a changed plan file in a worktree does not change what `load_plan` returns. No lock is taken over because it is old.
- **STRIDE:** S: another session's id is refused; who typed an answer cannot be verified, and the record does not claim it. T: outside the Codex sandbox's reach (P38); Git wins on disagreement. R: `actions.jsonl`. I: no
  conversation text. D: a stale mutex dies with its process. E: names must match the id grammar.
- **risk:** the state table drives every other operation. A wrong move loses or repeats finished work.

#### T7: The sandbox profiles and their proof
- **owns:** see front matter. **estimate:** 60. **depends_on:** T1
- **read_first:** DESIGN 3 L22, L31, L21 (first sentence); section 4 (`.codex` row); EVIDENCE P54, P57 to P59, P61, P63 to P67, P70
- **action:**
  1. `confined` builds the exact commands of L22, with `codex` from `krun_env.find_program("codex", run.record)`. The profile name is new for every checks call: `k` plus 16 hex characters. The profile is always named. The root is always the worktree root; `krun_env.wrap` applies a runner's folder inside.
     > codex sandbox -C <worktree> -P :workspace -- <argv>
     > **Nothing is ever run outside the sandbox instead, and it is never offered.**
  2. `prove` runs one fixed script in the profile: this module started with `-I -B` and `--probe`, and the paths of `<main>`, a sibling folder and `<common>` from the run. A pure function reads the result, one test per row of L22's table.
     > The direct connection test is one TCP connect to `1.1.1.1:443` with a 3-second timeout. It sends no data and closes at once.
     > An unreachable network is therefore never read as a refusal.
  3. `ensure_proved` repeats the proof at run start, when the Codex version changes, and when the worktree's `.codex` digest changed. Local-only falls back to strict and the notes say so. If strict fails, `Refusal`.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_sandbox.py`
- **acceptance_criteria:**
  - Two checks calls use two different profile names. Every setting of L22 is passed explicitly.
  - `codex_local`: with a temporary `CODEX_HOME`, writes to `<main>`, a sibling folder and `<common>` are refused, a local connection works in local-only, and the proxy refuses `CONNECT example.com:443`.
  - A project `.codex/config.toml` that opens the default profile has no effect (`codex_local`).
  - `codex_local`: a check root outside the project (sibling of `<main>`) can be written, runs a linked package, and `<main>` cannot be written from it.
  - A project in a temporary folder fails the proof with a message that names the reason.
  - A-B4: a fake `codex` in a project folder that is first on `PATH` is never started.
  - Negative: with no `codex` program `confined` raises, and the injected runner records no call at all. A timeout or an unreachable network is not "proved".
- **STRIDE:** S: a project profile of the same name; random or built-in names. T: writes outside; proof. R: profile and version are stored. I: one connection attempt to a fixed address, no data. D: no proof, no run. E: no
  route outside the sandbox.
- **risk:** if the arguments are built wrongly and the proof does not notice, worker code runs with full access.

#### T8: Session facts, stopped workers and the push block
- **owns:** see front matter. **estimate:** 80. **depends_on:** T1
- **read_first:** DESIGN 3 L34, L35, L36, L46 (first sentence); L5 (`pushBlock` values); EVIDENCE P23 to P26, P35, P38, P39, P60
- **action:**
  1. `codex_session.py` (L35). Keep only the four fields; never return, log or raise conversation text. `approval_status` names the settings that differ.
     > "Codex Desktop" is `app` (P22); an originator containing "exec" is `exec`; any other known value is `cli`. No record, an ephemeral session or a new value is `unknown`
     > It requires automatic approval.
  2. `krun_process.py` (L36): the three searches, with the command itself and its parents left out. macOS uses `/bin/ps` and `/usr/sbin/lsof` by absolute path, Linux `/proc`. The lister is injectable.
     > any program recorded by the launcher, matched by process id **and** start time
     > `krun_process.can_inspect()` is false there and the check always reports `unconfirmed`
     A failed search on macOS or Linux is `unconfirmed` with the reason. Report programs that run elsewhere in `<main>` separately, for information.
  3. `krun_launch.py -- <argv>` starts the program without a shell and writes `<worktree>/.kata/launched/<pid>.json` with `{pid, startedAt, argv}`. Standard library only.
  4. `krun_pushblock.py` (L34): install, prove with a real `git hook run pre-push`, verify, remove. `verify` returns the state words of L5 and starts no hook.
     > by the `core.hooksPath` setting and the file's hash
     > An existing `pre-push` hook is never replaced: Kata reports it and asks. If `core.hooksPath` is set at any level, the block is not installed and Kata says none is active.
     > It is removed only if its content is still what Kata installed
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_codex_session.py tests/test_krun_process.py tests/test_krun_pushblock.py`
- **acceptance_criteria:**
  - A5.2 (rule half): `approval_status` reports a mismatch when an unattended run has on-the-spot approval.
  - A5.3: the four fields, unknown values, and no planted conversation text in output or errors.
  - A5.4: install, prove from `<main>` and a worktree, verify after a changed file and after a changed setting (no hook runs), `core.hooksPath`, a foreign hook kept, removal only when unchanged.
  - A7.1: a real background process is found by working folder, by open file and by command line. A7.2: a reused process id with another start time is not matched. A7.3 (report half): a check that cannot run gives `unconfirmed`.
  - Negative: `confirmed` is never returned when the turn has not ended, when a search failed, or when `can_inspect()` is false.
- **STRIDE:** S: a made-up mode in a session record is shown as read, never as proof. T: the hook's hash is stored. R: the message names the run. I: four fields only. D: `lsof` has a timeout, then `unconfirmed`. E: the launcher
  adds no rights.
- **risk:** a false `confirmed` puts two writers on the same files.

#### T9: Codex workers from Claude Code, roles and models
- **owns:** see front matter. **estimate:** 50. **depends_on:** T1
- **read_first:** DESIGN 3 L1, L38, L39, L45; section 5 BC-12; `tools/kata_dispatch.py:43-216`, `tools/tests/test_kata_dispatch.py:119-145`, `tools/kata_roles.py`, `tools/kata_models.py:129-200`
- **action:** keep the change small and separable (D1).
  1. `codex_command` (L38), exactly:
     > codex exec --skip-git-repo-check --cd <worktree> --sandbox <mode> -c approval_policy="never" [--model <m>] -o <resultPath> <prompt>
     > `--model` is left out when the model is `None` or empty.
     A write brief says which files may be changed, that the worker must not commit, and "Emit that JSON object as your FINAL message; it is captured automatically." A read-only brief keeps today's sentence.
     > The words "do not write files" stay for read-only roles only.
  2. `_subprocess_runner` starts a process group with `krun_env.group_kwargs` and stops it with `krun_env.stop_group` on timeout or a non-zero exit. It still raises `TimeoutExpired` with the captured text.
     `test_subprocess_runner_closes_stdin` replaces `subprocess.run`; it now replaces the process start and still checks that standard input is closed.
  3. `build_brief` accepts `model=None`. The model rule (L39) applies to a role on Codex when the Codex command is built:
     > a relative token (`tools/kata_roles.py:51`) is ignored and reported; a name for which `tier_token_of` (`tools/kata_models.py:152`) or the Claude ladder (`:129`) recognises a Claude model is an error; any other name is passed on
  4. `kata_roles.resolve_roles`: the message says "must run on the conducting host". When `host_platform="codex"`, any role on another platform is refused with the reason of L1. Results for the default host stay the same.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider "tests/test_kata_dispatch.py::test_a3_18_write_prompt_policy_and_group_stop" tests/test_kata_dispatch.py tests/test_kata_roles.py tests/test_dispatch_authoring_smoke.py`
- **acceptance_criteria:**
  - A3.18: prompt and policy as quoted; a child that started a grandchild is stopped on timeout and on failure; the Windows commands are checked with a fake.
  - `anchor-1` on Codex is ignored and reported; `claude-opus-5` on Codex is an error; `gpt-5-codex` passes.
  - Negative: a write prompt does not contain "do not write files", and `--model` with an empty value never appears.
  - `test_kata_roles.py` changes only in the message text and new cases (BC-12).
- **STRIDE:** S: none. T: a worker changes foreign files; caught at the commit (T19). R: result envelope as today. I: stderr tail as today. D: the group stop ends children. E: policy `never` refuses requests to leave the sandbox.
- **risk:** an unmerged trust-model branch also edits this code. Large changes make that merge hard.

#### T10: TypeScript contracts and ownership in any language
- **owns:** see front matter. **estimate:** 75. **depends_on:** T1, T2
- **read_first:** DESIGN 3 L42; section 5 BC-3 and "Intended changes"; `tools/contract_edges.py:233-392`, `tools/contract_gate.py:272-405`, `:462`; `ts_graph.Resolver` and `ts_graph.imports` from T2
- **action:**
  1. `ts_surface.surface_items` (L42):
     > every exported declaration and its types, in normalised whitespace, without bodies or comments. Default exports, each overload, and re-exports count.
     > An exported function, arrow function or constant with no written type fails, naming it. A parse error fails.
  2. `contract_edges.py`: `surface_hash` over both languages, both stub markers, a top-level `.kata` skipped, TypeScript in `edge_honesty`.
     > It raises if the folder has neither language, or has TypeScript but no `index.ts` at its top. Python-only hashes do not change.
  3. `contract_gate.py`: `dangling_contract_imports`, `expand_ownership_paths`, and NEW `find_test_files`.
     > An unresolved import blocks the contract gate only if it points into a contract folder.
     > A folder with no files raises, and that is decided **before** contract folders are excluded.
     `find_test_files` works on the list it is given and starts no process.
     > applies today's Python convention plus `*.test.*`, `*.spec.*` and `__tests__/` for TypeScript, anywhere
  4. Sample contracts in `tools/tests/fixtures/ts/contracts/`.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_ts_surface.py tests/test_contract_edges.py tests/test_contract_gate.py tests/test_backcompat_codex_parity.py`
- **acceptance_criteria:**
  - A11.3: a body edit keeps the hash, a type edit changes it, an untyped export is named.
  - A11.4: a TypeScript-only folder expands to its files, an ignored file is left out, an empty folder raises, and each test-file name form is found.
  - A dependent test that imports the provider's own `.ts` file is a violation.
  - Negative: no existing Python hash changes (BC-3), and no TypeScript folder gives an empty result without an error.
- **STRIDE:** S: none. T: a changed contract surface; the hash. R: supersede trailers as today. I: none. D: a parse error stops the gate with the file name. E: none, files are only parsed.
- **risk:** a surface item that is missed lets two parallel tasks build against different types.

### Wave 3

#### T11: Worktrees, starting, stopping, merging
- **owns:** see front matter. **estimate:** 105. **depends_on:** T4, T6, T8
- **read_first:** DESIGN 3 L2 (what an open question blocks), L7, L8 (`installs`), L10, L13, L14, L18 (merges while a fingerprint is open, evidence restore), L19 (conditions, partial removal, throwaway), L12 (naming a worktree), L20, L28 (links in a worktree), L33 (file access), L36 (settled table); section 4; `tools/kata_trail.py:91`, `tools/kata_restore.py:206`
- **action:**
  1. `create_integration`, `throwaway`, `remove` and the five operations of section 2. Each item is recorded as `planned`, made, then `created`; before removal it is `removing`.
     Test folders lie in `tmp_path`; see T1 for the list of temporary folders.
     `throwaway` makes its worktree at `outside_folder(..., "checks")/<n>`, links packages and refuses a second one while one exists. Its removal is one function, `remove_throwaway(run, item)`, that also works after a crash (T17 calls it).
     > They lie at `<install-root>/checks/<repo-key>/<run-id>/<n>`
  2. Names and places (L10). Links are made with `package_links.link_tree`, recorded, and removed one by one before the folder.
     > `kata/<run-id>/integration`, `kata/<run-id>/task/<task>`, and for later attempts `kata/<run-id>/task/<task>-attempt<n>`. An existing name is refused.
  3. `task-start` (L7, L10): the four modes, the dependency rule, disjoint files, and the limit. A task in `installs`, or that owns a `package.json` or lockfile, runs alone (L8).
     > fewer than 3 Codex attempts are running
     > While the integration check is `failed` it accepts only `--repair` and `--continue` (L7).
     > A start refused for capacity changes no state and is not a failure.
     A new dependent of a task whose repair is open waits. A retry of a repair is a repair. The result returns the absolute path and the brief fields.
  4. `task-stopped`, `stop-check` and "settled" (L36). `--host-confirmed` is accepted only when the worker is `claude-native`.
     > `stop-check` returned `confirmed`. A normal report (`reported`) is not enough
  5. `integrate` and `restore-integration` (L14). `integrate` calls `require_open_for_work`. A conflict aborts the merge and refuses. With `--fingerprint N`, `restore-integration` also calls `krun_fingerprint.restore_evidence`. Import that module inside the function; T12 is in the same wave.
     > merges `committed` work into the integration branch with `git merge --no-ff --no-verify` and a message that ends with `Kata-Run`, `Kata-Kind: merge` and `Kata-Task` trailers
     > (except, on `failed`, an attempt whose `repair.whileFailed` is true)
  6. `remove` applies every condition of L19, never forces, and deletes no branch.
     > The command deletes no branch: merged task branches stay, as today, and closeout lists them.
     Reads, writes and deletions go through `read_in`, `write_in` and `remove_in`. `rebuildable` comes from `krun_record.config(run)`. Where `can_inspect()` is false, the process condition is dropped. A partial deletion leaves the item `removing`.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_worktree.py`
- **acceptance_criteria:**
  - A1.2: a fourth start is refused with no state change and works after one ends. A2.1: a dependent of a failed task exits 2. A2.2: a failed integration check blocks other merges. A2.5: with the check `failed`, `--continue` goes on, a new
    start and a retry are refused, `--repair` starts and merges, also for an owner that had passed. A2.6: new dependents of a task under repair wait.
  - A6.4: no merge while an evaluator or red-team fingerprint is open. A5.1 (operation half).
  - A7.3 (retry half), A7.4: a retry uses a new path. A7.5: a Claude native worker is retried after `--host-confirmed`. A7.6: with `can_inspect()` false a same-session Codex retry is refused.
  - A12.9: with `can_inspect()` false a merged worktree is removed; one whose deletion fails partway is kept as `removing`. A12.2 (remove half): each unsafe worktree is kept with a reason. A12.6 (worktree half).
  - R-B5: a throwaway worktree lies outside `<main>`, its package links resolve, and it is gone afterwards.
  - A second `throwaway` is refused while one is recorded, and a linked `.kata` in a worktree is never followed by a write or a removal.
  - Negative: no worktree with an uncommitted, untracked, unknown ignored or submodule file is removed. `restore-integration` never moves a branch.
- **STRIDE:** S: a branch moved by something else; the tip is compared. T: conflicts are never resolved by hand. R: items and actions. I: file names only. D: partial removal is resumable. E: removal happens only inside a recorded path that
  Git's own list confirms.
- **risk:** a wrong removal condition deletes unfinished work for good.

#### T12: Fingerprints, evidence and the safety copy
- **owns:** see front matter. **estimate:** 85. **depends_on:** T6
- **read_first:** DESIGN 3 L5 (`inputs/`), L8 (first sentence), L15, L18, L20, L33 (file access); section 4 (evaluator rows, disk full); L32 (`fingerprint`); `tools/contract_edges.py:246`
- **action:**
  1. `take`, `compare`, `restore_evidence` and `op_fingerprint` over the five parts, with L18's outcome for each. The file shape is in L18 and section 2. `compare` changes nothing on disk.
     > the plan in `<main>` against the copies in `<run>/inputs/`; dependency lockfiles, wherever they are
     > Left out: ignored files, the rebuildable folders of L20, and test reports under `.kata/`. If any part cannot be taken, the gate fails.
     > A second mismatch stops the run.
     > For it the integration worktree must be clean and at the latest commit in the record.
     Save the difference to `<run>/diffs/` before anything is restored. An `inputs` change gives no automatic retry.
  2. `accept_inputs` (L18): replaces the copy in `inputs/`, keeps the old one under a new name, and updates the recorded hashes. Tasks and checks still read the plan from its commit (L8).
  3. The main-checkout state and safety copy (L15), with `copy-size` and `uncovered-folder` as `Question` codes raised by the caller from `MainState`.
     > Later comparisons use hashes and no Git there.
     > `STEERING.md` and `.kata/` are left out of the comparison.
     > A change to `STEERING.md` is reported and never stops the run. Its text is never taken as a choice, an approval or a waiver.
     `compare_main` never changes the operator's files. All reads in `<main>` go through `read_in`; a link is recorded as a link.
  4. Accepting (L18): `accept_inputs` and `accept_main` recompute the difference first.
     > If it is missing or the difference has changed since, the choice is refused, and the refusal lists the difference and its hash.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_fingerprint.py`
- **acceptance_criteria:**
  - A6.1: a change to each part gives the outcome L18 states. A6.2: a second mismatch stops. A6.6: a researcher overlaps a merge and its result is discarded, retried once, then parked.
  - After a void verdict, the integration worktree and the evidence equal the "before" value.
  - After `accept_inputs` with an edited `kata.config`, `compare` matches, `config(run)` returns the new value and the old copy is still there. `compare` twice gives the same answer and leaves the file unchanged.
  - R-N6: accepting with no hash, or after one more edit, is refused and names the new difference; with the right hash it works.
  - B-M7: an edited `STEERING.md` is named in the notes and nothing is refused.
  - A nested repository and a submodule inside `<main>` are hashed file by file without running their Git settings again.
  - Negative: a change in `<main>` outside `inputs` never voids a verdict and is never reverted. The word "prevented" does not appear in any message.
- **STRIDE:** S: none. T: evidence edited by a judge; protected copy. R: differences are saved. I: copies stay in the Git folder and are never committed. D: a full disk fails `begin` cleanly. E: comparisons run no project program.
- **risk:** a part left out silently lets an evaluator change its own evidence.

#### T13: Project hooks and waivers
- **owns:** see front matter. **estimate:** 90. **depends_on:** T6, T7
- **read_first:** DESIGN 3 L26, L27, L8 (a plan that edits a hook), L16 step 7, L33 (file access), L12 (guard); EVIDENCE P40, P54 to P56
- **action:**
  1. `save_hooks` and `changed_hooks` (L26). `begin` calls the first after the push block is installed.
     > For the Husky layout (`.husky/_`) it is `.husky`, so the scripts that the generated files call come too. Files that Git tracks come from the starting commit, the others from `<main>`.
     > The exception is a hook entry file (a file named after a Git hook) that the plan gives to a task: it may differ, and the starting copy still runs.
     `plan_conflicts` names every other file of the hook folder that a plan gives to a task; T26 refuses on it. A folder outside the project is copied and compared too; read the setting as a path.
  2. `run_hooks` (L26), confined with the hooks profile, in this order when present:
     > `pre-commit`, `prepare-commit-msg <file> message`, `commit-msg <file>`
     > The call is `git hook run <name> -- <args>`, in the form of L12.
     > Hooks run with `-c core.hooksPath=<run>/hooks/<hooksDir>`, still confined.
     > It is created as a new file and read back without following a link (L33).
     > A missing hook is never recorded as passed.
     The result holds hook name, hook hash, tree id and exit code.
     > committed only if its `Kata-*` lines are exactly those that Kata wrote.
     Start hooks with `krun_git.hook_argv` and `krun_env.operator_environ`. `hook_argv` names `git` by the path from `find_program`. Test: a fake `git` first on the operator's `PATH`, in a project folder, is never started and a failing hook still fails.
     > A hook sees only what Git itself passes on from the call: the repository, the worktree and `core.hooksPath`.
  3. `test_hooks` (L27) in the worktree it is given: a small staged change to one tracked file of each type the plan will edit, and a sample message. States `passed`, `failed`, `not tested`, `waived`.
     > A hook with no real sample is "not tested" and gets the same choice as a failed one.
  4. A later failure blocks the commit. Attended, `skip-hook` with scope `commit:<task>#<n>` lets that one attempt pass. The question says that skipping a hook skips everything inside it, such as a secret scan.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_hooks.py`
- **acceptance_criteria:**
  - A3.15 (`codex_local`): a hook sees staged content, its exit code comes back, and it cannot write outside the worktree.
  - A3.16: a Husky-style hook that exists only in `<main>` still blocks. With `.husky/pre-commit` calling `.husky/helper.sh`, a helper changed in a worktree is named by `changed_hooks`, and the commit is refused. `plan_conflicts` names that helper when a plan gives it to a task, and does not name `.husky/pre-commit`.
  - R-N1: a hook that runs `git diff --cached --name-only -- '*.py'` sees the staged file, and its `GIT_*` variables hold nothing of Kata but `core.hooksPath`.
  - R-N4: hooks in a folder outside the project run from the copy, and a later change there is named.
  - A script outside the hook folder runs as it is in the worktree (the stated limit).
  - A `commit-msg` hook that edits the message changes the commit. One that removes, changes, doubles or adds a `Kata-*` line blocks it. A linked `.kata` is refused. A3.17 (hook half): one waiver covers one hook and one run, or one commit.
  - Negative: a hook that could not run is never `passed`. No code path runs a hook without `confined`.
- **STRIDE:** S: a worker's answer posing as the operator's; not verifiable, stated. T: a hook edited in the worktree; the starting hash. R: waivers are quoted and listed with their commits. I: hook output goes to local logs. D: timeout. E: hooks run only in
  the sandbox.
- **risk:** a hook skipped without a record lets a secret into a commit.

#### T14: Package installs and Python environments
- **owns:** see front matter. **estimate:** 95. **depends_on:** T4, T6, T7
- **read_first:** DESIGN 3 L28, L29, L23, L19 (`close`), L31, L32 (`install-packages`); EVIDENCE P52, P64, P68; ledger D34; `tools/lockfiles.py` (T4); `tools/kata_preflight.py` `_build_argv`
- **action:**
  1. `op_install_packages` (L28), exact commands:
     > `npm ci --ignore-scripts --allow-git=none`, `pnpm install --frozen-lockfile --ignore-scripts`, or `yarn install --frozen-lockfile --ignore-scripts` (`--immutable --mode=skip-build` when `.yarnrc.yml` exists)
     > **The run's package folder** is `<install-root>/packages/<repo-key>/<run-id>/`, where `<repo-key>` is the first 16 hex characters of the SHA-256 of the `<common>` path.
     > The approval text names it, and every host that will be contacted.
     > An npm whose `npm config ls -l` does not list `allow-git` is refused.
     > The installed version is asked in the run's empty folder, with `COREPACK_ENABLE_NETWORK=0`.
     > only `PATH` (L31), `HOME` (`USERPROFILE` on Windows), the temporary folder, language and proxy variables.
     The folder comes from `krun_env.outside_folder`. Files are read with `read_in`, checked with `lockfiles`, and the checked bytes are what is written.
     It needs `--approved` text; the question names the folder and what was checked. A package that needs its script is named and asked for separately; unattended, the task is parked.
  2. Python dependencies (L29):
     > `uv pip install --only-binary :all: --require-hashes` from an exported lock, into an environment in the run's package folder (L28). The project itself is never installed, because its build script could run. Only `uv export --frozen --no-python-downloads --no-emit-project --no-emit-workspace` reads the project.
     > `uv venv` and `uv pip install` start in the run's folder with `--no-config --no-python-downloads`
     > `--python` names the base interpreter that `begin` stored in `basePythons`, before any worker could edit the environment.
     > A path in `<main>`, `<common>`, a worktree or a temporary folder is refused.
     `krun_packages.base_pythons(main, deps) -> dict[str, str]` finds them for `begin` (T20 calls it). Test: change `pyvenv.cfg` after `begin`; the changed path is never started.
     > The index is the one that `uv.lock` names, given with `--default-index` (further ones with `--index`), `https` only.
     > The environment's path is stored in `packages.python`, and every later check uses it (L23).
  3. `import_origins` finds each project module's origin, confined, without importing it. An origin outside `root`, or no environment, is a `Problem`.
  4. Record the set as `packages.set` and an item. The integration worktree and later worktrees link to it.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_packages.py`
- **acceptance_criteria:**
  - Each manager gets exactly its quoted command, checked with a fake runner. No test downloads.
  - Each refused file, `.npmrc` key and lockfile entry is refused by name before the manager starts (one test per check; the forms are tested in T4).
  - B-B3 (skips without `npm`): with a hostile `package.json` and `.npmrc` in `<main>` and in `<common>`, an offline install of a project with no dependencies runs in the run's folder and changes nothing in `<main>`. An install root inside the project is refused.
  - A pnpm project's `pnpm-workspace.yaml` is checked and copied (AM-39).
  - R-B2: an npm that does not list `allow-git` is refused. The approval text lists the hosts of the lockfile and of the registries.
  - R-N2 (skips without `uv`): with a project whose `[tool.uv]` names a local mirror address, another index and managed Python only, the offline `uv venv` uses the given interpreter and a verbose dry run of the install names neither address.
  - The manager's environment holds no `npm_config_*`, `NODE_OPTIONS`, `UV_*`, `PIP_*` or token variable.
  - A-B10: after an approved install, `check_env` names the new environment.
  - An editable install that points at `<main>` is reported by `import_origins` when the source folder is not first, and not when it is (P68).
  - Negative: without `--approved` nothing runs. No environment or `node_modules` is ever created inside a worktree by an install.
- **STRIDE:** S: a fake package manager; `find_program`. T: a changed lockfile; frozen mode. R: the approval text and files are logged. I: `.npmrc` is copied, never printed. D: timeout, the half-made set is removed. E: install scripts are off.
- **risk:** one missed setting that runs a program during an install gives project code the operator's rights.

#### T15: Installed set and the Codex adapter
- **owns:** see front matter. **estimate:** 75. **depends_on:** T1, T2, T5
- **read_first:** DESIGN 3 L2 (form), L3, L4, L12 ("Imported helpers"), L30, L31 (`--program-dir`), L33 (file access), L36 (stop text), L37 (second and third bullet), L47; sections 2.1 and 2.5; `tools/kata_install.py:59-200`, `:360-388`; `adapters/claude/hooks/kata-precompact.py`; `adapters/claude/settings.snippet.json`
- **action:**
  1. `install_set.py`: `build` and `verify` (L30). Build in a temporary sibling, then rename. `current.json` holds what L30 and L31 name.
     > It holds `tools/` without tests, `adapters/`, `protocol/`, `AGENTS.md`, `docs/`, and on Codex also `skills/` and `modules/`, plus `venv/` with only Kata's runtime dependencies.
     > creates `venv/` with `uv sync --frozen --no-dev --project <source>/tools --python <tools_python>`, with `UV_PROJECT_ENVIRONMENT=<set>/venv` and `UV_LINK_MODE=copy`
     > Otherwise the build fails and names the package.
     Tested while planning, offline with a warm cache: it works, writes nothing into the source folder, and still runs after the rename. With an empty cache it fails and names the package. Tests set `UV_OFFLINE=1`.
  2. `check_host_files` and `record_host_files` (L37). Findings `{path, kind: "altered"|"foreign"|"missing"|"stale"}`. On Windows, hash text with line endings normalised.
  3. `adapters/codex/BINDINGS.md`: the L3 table, the tools each step needs, and how a missing tool stops the step by name; how to find `<set>` from `current.json`; how to start `krun` and every other file of the set (L30, always with `-B`) and that it is requested outside the sandbox; the numbered question
     form (L2); the fixed stop text, exactly:
     > "End every program you started. Do nothing else. Reply when done."
     It also covers: worker brief rules (absolute worktree path, no commits, `krun_launch.py`), workers and evaluators start with `fork_turns: "none"`, at most 3 workers, the question whether a `/goal` is active (L47), and the text a conductor follows after compaction or in a new chat:
     `krun status`, then `krun resume`. Name no goal tool as something to call.
  4. Codex hooks (L4): `hooks.snippet.json` and two scripts that call the same functions as the Claude ones (`find_handoff`, `kata_trail.snapshot_board`). They never fail the session. Commands in the snippet use `-B`, and both scripts set `sys.dont_write_bytecode = True` first. They write with `write_in`.
     The compaction script calls `snapshot_board` inside `krun_env.own_environment(<main>)`.
     > The compaction hook takes the board snapshot and prints nothing, because Codex rejects unknown output fields. Each hook writes `<main>/.kata/hooks-seen/<session-id>.json`.
  5. `adapters/codex/README.md`: what it is, install command, limits. State only what was observed; name each surface.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_install_set.py tests/test_codex_hooks.py`
- **acceptance_criteria:**
  - A8.5 (set half): one changed, added or removed file is reported by `verify`. A8.7 (set half): only files of the given source folder reach the set.
  - A8.3 (function half): altered, foreign, missing and stale are each found.
  - The set's Python imports `yaml`, `rich`, `tree_sitter`, `tree_sitter_python` and `tree_sitter_typescript` with `-I`, and does not import `pytest`.
  - B-B1: with a planted `reference-transaction` hook, the compaction hook does not start it.
  - C-B4: after a real run of each hook from a built set, `verify` is clean and the set holds no `__pycache__`.
  - Both hooks run with a real payload; the session-start output equals L4's shape; the compaction hook prints nothing.
  - Negative: a crash during `build` leaves no folder with the final name, and an existing set is never edited in place.
- **STRIDE:** S: a set for another commit; name and manifest agree. T: hashes at every start. R: the manifest names the commit. I: hashes only. D: a failed build keeps the old set. E: only Kata's own runtime files are copied.
- **risk:** if the set is incomplete, every Codex run stops at its first command.

### Wave 4

#### T16: Running and judging checks
- **owns:** see front matter. **estimate:** 110. **depends_on:** T3, T4, T6, T7, T11, T12, T13, T14
- **read_first:** DESIGN 3 L7 (moves), L21, L22, L23, L24, L32 (host table), L33 (file access), L43, L18 (closing, `inputs`), L19 (throwaway), L5 (`results/`); section 4 (expected-to-fix rows); section 2 above (helpers); `tools/run_result.py:76`, `tools/footprint.py`
- **action:**
  1. `run_check` (L21): builds the calls from the plan's `verify`, the declared runners, or `target.baselineGate`; runs them through `confined`; stores the exact L21 result. It records `KATA_COPY_ROOT` as an item before the check starts.
     > Default timeout is 1,800 seconds per command; a timeout is a failure and stops the process group.
     > `check --level evaluation --fingerprint N`, and `record-check` for that level, compare first and refuse on a mismatch.
     > Integration, evaluation and mutation checks run in a new throwaway worktree of the recorded integration commit, prepared like the one of `start-checks`, outside `<main>`, and removed afterwards (L19).
     > Runners, `target.baselineGate`, `rebuildable` and the scan setting are read only from `<run>/inputs/kata.config`, never from the live file.
     Folder, commit and preparation come from `prepared`, which `krun_start` (T26) also uses. `task` loads the plan from its commit. `integration-check` runs every declared runner and moves the tasks (L7). It writes `RESULT.json` and `footprint.json` in the shape of `gate_emit` to the integration worktree's `.kata/`, with `write_in`, because L18 protects them there. No other level writes these two. `--select` on an evaluation check
     limits the run, and that result is marked partial and never satisfies `verdict`.
  2. `judge` is pure and covers every row and sentence of L24. History comes from stored results.
     > Zero tests found is still a failure at integration and evaluation.
     > Missing, renamed, disabled or not run at the final evaluation counts as failing.
     > Kata never selects or recommends `expect-fix` as a default.
     > it becomes ordinary only after an integration pass
  3. `op_verdict`, in L24's order:
     > void; a refusal (exit 2, the fingerprint stays open) if no full evaluation check is stored for that fingerprint at the recorded integration commit, or only a partial one; `NEEDS_WORK` if the evaluator said so, any full evaluation check for that fingerprint failed, even if a later one passed, or an expected-to-fix test is not passing; `UNVERIFIED` if any criterion is unverified; otherwise `PASS`.
     A criterion covered only by a skipped test must be passed as `--unverified`; the result lists skipped tests so that the caller can see them.
  4. Mutation level: `mutation_run.py --specs <file from --select>` inside the sandbox; skipped tests are left out and named. Read its records with `read_in` before the throwaway worktree goes, then write `mutation.json` as `{"records": [...], "allNonVacuous": ...}` (`tools/gate_emit.py:143-152`).
     > `integration-check` and `check --level mutation` write evidence, so they are refused while a judging fingerprint is open.
  5. `op_record_check` when Claude Code conducts: reads a `RESULT.json` of today's shape (or `mutation.json` for that level), stores it as an L21 result and moves the tasks (L7). For integration and evaluation its `resultSha` must be the recorded integration commit. For evaluation it needs `--fingerprint` and compares first.
     The verdict is `PASS` only with exit code 0 and no failed test. It cannot see whether the whole suite ran; `partial` is false and the text of T22 says to register only full runs. When Claude Code conducts, `integration-check` and `check` refuse and name `record-check`. `record-check --level task` stores the tree id of the working files in `tree`, so that T19 can see later changes.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_checks.py`
- **acceptance_criteria:**
  - A2.3: one test per row and rule of L24, including no named test, unattended, deleted test, renamed test, skip after expect-fix. A2.4: a timeout is a failure.
  - A6.3: an evaluation check after a temporary edit is refused and no test runs. A6.5: no input turns `UNVERIFIED` into `PASS`.
  - A12.5: the copy folder is in the record before the check starts. A12.10: throwaway worktrees are gone after an integration and an evaluation check, also after a failure or a timeout, and never two exist.
  - B-B5: an ignored file in the integration worktree that would make a failing test pass does not change the result. `RESULT.json` and `footprint.json` are in the integration worktree afterwards.
  - C-B1: in a Claude-only run, `record-check --level integration` moves the tasks, and `record-check --level evaluation --fingerprint N` followed by `verdict` gives `PASS`. A result for another commit, or after an edit in the integration worktree, is refused.
  - C-B2: `mutation.json` is in the integration worktree after the throwaway worktree is gone and equals what `gate_emit` writes for the same records. Mutation and integration checks are refused while an evaluator's fingerprint is open, and an evaluation check leaves all three files unchanged.
  - R-B5: with `pytest.ini` and `conftest.py` in `<main>/.kata/` that deselect every test, a failing test still fails the integration check. Mutation copies lie below the throwaway worktree.
  - R-N1: a test that prints its environment shows no `GIT_*`.
  - B-B6: a runner or `baselineGate` edited in the live `kata.config` is not used; after `accept-inputs` it is.
  - B-B9: `verdict` is refused, and the fingerprint stays open, with no evaluation check, with only a partial one, with one for another fingerprint, and with one at an older commit. With a failed full one it is `NEEDS_WORK`, also when a later one for the same fingerprint passed (R-N9).
  - Negative: no comparison with a run outside the sandbox happens or is offered. A worker's own test run changes nothing in the record.
- **STRIDE:** S: a report claiming a pass; exit code and evaluator. T: a check that edits files; hashes at the commit. R: results and logs. I: logs stay in the Git folder. D: timeouts. E: `confined` only.
- **risk:** one wrong branch in `judge` turns a failing run into a pass.

#### T17: Cleanup, closing and resuming
- **owns:** see front matter. **estimate:** 95. **depends_on:** T6, T8, T11, T12
- **read_first:** DESIGN 3 L4 (`status` and hooks-seen), L6, L9, L12 (naming a worktree), L20 and L21 (settings only from `inputs/`), L28 (package folder), L33 (file access), L15 (copy removal), L19, L20, L34 (removal), L36 (last paragraph), L46; section 4, all crash rows; L32 (`sweep`, `close`, `close-old`, `status`, `resume`)
- **action:**
  1. `krun_sweep.py`: `register-copy`, `sweep`, `close`, `close-old`. `register-copy --purpose mutation` makes, records and returns `outside_folder(..., "checks")/copies`. `sweep` and `resume` remove a leftover throwaway worktree with T11's `remove_throwaway`, and `close` removes the run's empty `checks/` folder. The rebuildable list comes from `krun_env`. A half-removed folder is finished as L19 says:
     > files whose content equals the recorded branch tip, and L20's rebuildable files. Anything else keeps the folder, and it is listed.
     > closeout lists names, never contents
     The run's package folder is removed only if it equals `outside_folder(..., "packages")` of this run; empty parents up to `packages/` go too.
     `close` order: `sweep`, run packages, integration worktree, reference comparison, push block, safety copy, lock. `--incomplete` keeps what L32 names.
     > It exits 5 on a leftover it cannot explain. That makes closeout unclean and does not change the quality verdict.
     > Normal closeout always releases the lock, even when leftovers make it unclean.
  2. `close-old` needs the quoted confirmation, checks that nothing runs, and where `can_inspect()` is false records "operator-stated, not verified".
  3. Reference comparison (L46): every branch, tag and remote-tracking change that the action log does not explain is flagged.
  4. `krun_resume.classify` is pure over a record and a Git snapshot and follows L9 for each of the nine states. `resume` repairs what section 4 describes, one row at a time, and moves the lock. `status` writes nothing and says what to do next.
     > a task parked from `running` gets `parkedFrom: unverified`, because its worker is gone.
     > No run record: on Codex, stop and report.
     A half-removed worktree has only its own record cleared with `git worktree remove <path>`. A fingerprint left open is closed as void.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_sweep.py tests/test_krun_resume.py`
- **acceptance_criteria:**
  - C-m3: a throwaway worktree left by a stop during a check, with files that the check created, is removed by `resume` and by `sweep`; a task worktree beside it is not touched.
  - B-B6: a `rebuildable` name added to the live `kata.config` deletes nothing.
  - A4.2: each of the nine states is classified and gets its next step. B-B11: a task parked from `running` becomes `parkedFrom: unverified` in a new session; its answer leads to a new attempt. In the same session nothing changes. A4.1 (state half): each crash row of section 4 is repaired from a made-up record and Git state. A4.4 (Codex half). A4.5: `status` and `resume` give the full next step when no hook file exists. A4.7: where the
    process check is not possible, `resume` and `close-old` need the operator's answer and record it as not verified. A4.3 (resume half).
  - A12.10 (leftover half): see C-m3. A12.2: unmerged, dirty, untracked, `.env.local`, submodule and in-use worktrees are kept and explained. A12.3: declared and undeclared `dist`. A12.4: a crash at each point, then a sweep. A12.7: an unexplained leftover exits 5 and the lock is released. A12.8 (resume half): a foreign stale record survives.
    A12.9 (finish half).
  - Negative: no file is deleted that differs from the recorded tip and is not on the L20 list. No old lock is released without the quoted answer. Finished work is never set to run again without `Kata-Invalidated`.
- **STRIDE:** S: `resume` from a wrong session or host is refused. T: changed references are flagged. R: `sweep.json`. I: names only. D: a stuck lock has `close-old`. E: deletion only inside recorded paths.
- **risk:** wrong cleanup deletes unfinished work; wrong resume repeats or loses a merge.

#### T18: Installer and bootstraps
- **owns:** see front matter. **estimate:** 95. **depends_on:** T5, T15
- **read_first:** DESIGN 3 L3 (command table), L4, L30, L31 (`--program-dir`), L37, L44; section 2.3; section 5 BC-4 to BC-6; `tools/kata_install.py:173-200`, `:335-480`, `:645-790`, `:1127-1330`, `:1363-1938`; `install.sh`, `update.sh:280-424`
- **action:**
  1. `_install_codex(set_path, host_dir) -> dict` (L37). Codex leaves `_BEST_EFFORT`; Kiro stays. Default host folder is the home folder. Check host files before linking, link skills and shared folders from `<set>`, then record hashes after overlays.
     > `ok` is false if nothing was linked, if the shared folders or `BINDINGS.md` are missing, if no commit was supplied, or if the tool environment is missing.
     > Altered Kata copies and foreign entries at Kata names are listed and never overwritten without the operator's OK (`--replace-altered`; foreign entries must be moved by the operator).
     `_link_or_copy` is not changed.
  2. New options `--set-source`, `--install-root`, `--program-dir` (refused for a temporary folder, AM-43), `--replace-altered`. Uninstall removes Codex links and `<set>`. `--update`, `--factory-reset` and the overlay pass work for Codex.
  3. Claude Code gains `<set>` with the command; skills stay live links. If the set cannot be built:
     > skills are linked as today, the result says that worktrees cannot be created until the reinstall command is run
  4. `--install-hooks --platform codex` through `kata_host_settings.apply_hooks_change`, with the same consent flow.
  5. The Codex banner names the replacement for each `/kata-*` command (L3).
  6. Bootstraps (section 2.3): resolve the commit, export its files with `git archive` into a new folder `.source-*` in the install root (AM-48), pass `--git-sha <commit> --set-source <folder>`, and remove the folder afterwards. Same for `.ps1`. Remove the `--host-dir ~/.codex` example at `install.sh:7`. Git stays in the shell.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider "tests/test_kata_install.py::test_a8_1_codex_default_folder_shared_folders_and_bindings" tests/test_kata_install.py tests/test_install_cli_headless.py tests/test_install_update.py tests/test_install_banner_commands.py tests/test_install_commands.py tests/test_next_steps_banner.py tests/test_update_scripts.py tests/test_kata_install_vault_note.py`
- **acceptance_criteria:**
  - A8.1: with a temporary home, skills and the four shared folders are in `.agents/skills` and `BINDINGS.md` is in the set. A8.2: nothing linked gives `ok: false` and a non-zero exit.
  - A8.3 (installer half): altered and foreign entries are listed before linking and nothing is overwritten. A8.4: overlays that Kata manages are not mismatches.
  - A8.7 (script half): an uncommitted edit in the checkout does not reach the set, run with real Git and `KATA_SRC`. A8.8: no bootstrap or its help text suggests `~/.codex` as a skills folder.
  - BC-4: digest unchanged. BC-5, BC-6: existing Claude, Kiro and quick cases unmodified.
  - `--install-hooks --platform codex` writes only below a temporary home, never the real one. An unsupported platform still exits 3.
  - Negative: no installed Codex link points into a live checkout.
- **STRIDE:** S: the commit id comes from the shell; the set's name and manifest show it. T: altered copies are listed. R: `host-codex.json`. I: none. D: a failed build leaves the old install. E: nothing is run from the exported folder before it is verified.
- **risk:** a regression here breaks installs for every host, not only Codex.

### Wave 5

#### T19: The commit path
- **owns:** see front matter. **estimate:** 100. **depends_on:** T12, T13, T16
- **read_first:** DESIGN 3 L5 (`plan`, `integration`), L16, L17, L32 (host table), L2 (which operations a question refuses), L7 (moves), L12, L13, L15, L18, L26, L27, L33 (file access); section 4; EVIDENCE P43, P46, P48 to P51; `tools/git_guard.py:101`, `tools/contract_edges.py:87`
- **action:**
  1. `op_task_commit` does L16 steps 1 to 8 in that order. Call `krun_checks.run_check`, `krun_hooks.run_hooks` and `krun_fingerprint.compare_main`.
     > If they still change after 3 passes, refuse and name them.
     > `git --literal-pathspecs add -f --pathspec-from-file=- --pathspec-file-nul`. Refuse unless the staged names equal the list.
     > message from the file in `<run>/messages/`, `--cleanup=verbatim`. Confirm that `HEAD^{tree}` equals the recorded tree.
     > `node_modules`, virtual environments, `__pycache__`, tool caches and `.kata`
     States: `verified-uncommitted` after the check, `committed` after the commit, back to `unverified` when a later step refuses (AM-45), with a fault point at each write.
  2. The refusals listed after step 8, each with its own code. Unattended, a refusal that needs an answer parks the task (L15, L16, L27).
     > a default or protected branch (`tools/git_guard.py:101`), a branch that is not this run's, an empty file list, project hooks that differ from the starting version (L26), a result that does not match the staged tree
  3. `op_commit` with the L17 table as data. `--from-main` copies a file from `<main>` first. A `freeze` commit refuses a plan whose hash differs from the one in `start-checks`, and any freeze before `start-checks` has exited 0 (`startingCheck.done`). `freeze` sets `plan.commit`. `contract` checks `Kata-Invalidated` against `invalidation_set`, moves those tasks to `not-started` and updates `plan.commit`. Trailers are plain
     message text.
     > An unknown kind, a file outside the kind's list, a missing trailer or mixed kinds is refused.
     > The commit is refused, naming file and line, if a file contains the home folder, the absolute path of `<main>`, `<common>` or `<set>`, or a session id of the run.
     No commit of any kind while an evaluator or red-team fingerprint is open (L18).
  4. When Claude Code conducts Codex workers, step 5 uses the result registered with `record-check`, and the files must be unchanged since. `op_record_commit --kind` registers an ordinary Git commit (L17, last paragraph) through the same function that updates the record for `op_commit`.
     > `record-commit` refuses a commit that is not the tip of its branch or does not descend from the recorded one.
     In a run that Claude Code conducts without Codex workers, `op_commit` refuses and names `record-commit`. With Codex workers it works as on Codex, and `record-commit` accepts only `task` commits of Claude workers. On Codex `record-commit` and `record-check` are refused. One test per column of the host table, and one that a `closeout` commit with Codex workers runs the hooks confined.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_commit.py`
- **acceptance_criteria:**
  - A3.1 foreign file, A3.2 unlisted file, A3.3 ignored owned file, A3.4 case-only rename committed correctly, A3.5 nothing staged, A3.6 changed after the check, A3.7 changed hook, A3.8 protected branch, A3.9 wrong tree, A3.10 unknown kind, A3.11 missing trailer, A3.12 nested `.git`.
  - A3.17 (commit half): commits made without a waived hook are listed in the record.
  - A3.2 also: staged names that differ from the list are refused, with `pages/[id].tsx` beside `pages/d.tsx`.
  - A-B5: after `<main>`'s `kata.config` is edited and accepted with `choice`, the next task commit works.
  - A staged entry of mode `160000` (a submodule) that the base commit does not have is refused by name, in `task-commit` and `commit` (L12). It is planted with
    `git update-index --cacheinfo`, because the scan for nested `.git` does not see it.
  - B-M8: a closeout file with the home folder, an absolute repository path or a session id is refused with file and line; the same file with relative paths is committed. Home and session id come from `Deps`.
  - C-B1: in a Claude-only run each kind is registered. `freeze` sets `plan.commit`, `contract` updates it and resets the invalidated tasks, every kind except `task` moves the recorded integration commit, and `task` gives `committed`. A commit whose direct parent is not the recorded one (kinds other than `task`), a freeze with another plan, a file outside the kind's list, a home path in a closeout file and a commit that is not the tip are each refused with the record unchanged.
  - B-M7: an edited `STEERING.md` does not stop a commit.
  - A freeze commit with another plan is refused. One edit in `<main>` stops one commit; unattended, it parks one task.
  - A linked `.kata` in the worktree: refused, nothing written through it.
  - Negative: after every refusal `HEAD` and the branch are unchanged, and no operation here can push, merge to a default branch or rewrite history.
- **STRIDE:** S: a worker posing as the conductor; session check. T: files swapped after the check; hashes and tree id. R: action log with the commit. I: ignored file names, never contents. D: 3 passes at most. E: commit with hooks off, settings vetted first.
- **risk:** this is the only path by which Codex work enters history. A gap here breaks AC-3.

#### T21: Protocol, validator pins and documentation
- **owns:** see front matter. **estimate:** 75. **depends_on:** T2, T3, T10, T15, T18
- **read_first:** DESIGN section 2.4 rows for `protocol/` and `docs/`; L5, L17, L41, L43, L1, L37, L44; section 4 "Honest limits"; section 6 (surfaces); `tools/validate_skills.py:526-606`, `:735-935`; `tools/tests/test_validate_prime_directives.py`, `tools/tests/test_validate_skills.py:235-246`
- **action:**
  1. `protocol/state.md:37`, `:45`: `.kata/` can hold unfinished work; the run record is named. Reword the clause pinned at `tools/validate_skills.py:764` and pin the new sentence in the same change. It must still say that Git is authoritative and must keep the word "disposable" for the cache, because an existing test requires it.
  2. `protocol/handoff.md:7`, `protocol/observability.md:17`: where to find the handoff and the run record. Keep the sentences that `tools/tests/test_live_proof_battery.py` reads. `protocol/graph.md`: `enum`, `declaration` and the three optional meta fields. `protocol/config.md`: `testRunners`,
     `rebuildable`, and the `roles` row.
  3. For the four fingerprinted files run `validate_skills.py --update-protocol-fingerprint`, read the difference, and paste the four values. Change no other pin. The report shows each old and new clause.
  4. Docs of the last row of section 2.4: Codex location, status and limits. Before section 9 has run, each Codex surface is "built, not yet verified". Say what is unverified: Windows, Jest, `ruff`. The Kata command, `krun`, gets one short section in `docs/SETUP.md` with install, reinstall and uninstall.
  5. `CONTEXT.md:823`: the heading says "designed, NOT BUILT". Change the status only.
  6. `README.md`: prose only. Do not touch the text between the `SKILL-INDEX` markers.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_text_docs.py tests/test_validate_skills.py tests/test_validate_prime_directives.py tests/test_prime_directives_guard.py tests/test_live_proof_battery.py && env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run python validate_skills.py`
- **acceptance_criteria:**
  - The validator reports 0 errors in this worktree. Both existing validator test files are unmodified.
  - `test_text_docs.py` checks: the new config and graph fields are documented; `docs/SETUP.md` names `~/.agents/skills`; no document calls Codex verified on a surface.
  - Negative: no clause was removed without a replacement of the same meaning, and no fingerprint changed for a file that was not edited.
- **STRIDE:** T: a weakened protocol sentence hidden in a re-pin; the old and new clauses are shown to the conductor. The other five do not apply: text only.
- **risk:** re-approving a fingerprint without reading weakens a contract that all agents follow.

#### T26: The start of a run
- **owns:** see front matter. **estimate:** 85. **depends_on:** T10, T11, T13, T14, T16
- **read_first:** DESIGN 3 L24 (starting check), L25 (signing), L27, L29, L22 (when the proof runs), L18 (leftovers), L19 (throwaway), L20 and L21 (settings from `inputs/`), L26 (what a plan may own), L43 (test ids), L5 (`startingCheck`, `plan`), L32 (`start-checks`, host table, exit 3, run-start order); section 4 (row "while `start-checks` waits"); `krun_checks.prepared` (T16)
- **action:**
  1. `op_start_checks` in recorded throwaway worktrees, one at a time, in this order: save plan path, plan hash and plan copy; sandbox proof; import origins; starting check; leftover files; security scan; signing; hooks. Tests and hooks run through T16, T7 and T13, Git through `krun_git`; this module does not import `subprocess`.
     > `start-checks` saves its result, the plan's path and hash, and a copy of the plan in `<run>/inputs/` **before** it asks (exit 3). `choice` accepts only what that result and that plan allow. The conductor then repeats `start-checks`. It applies the recorded choices, does not ask about them again, and goes on to the scan, signing and hooks.
     Save before each `Question`, with the fault point `start-result-saved`. A changed plan replaces the saved one and drops choices that the new plan no longer allows, and says so.
     The host table of L32 decides which steps run. For Claude Code only, the saving is all: no worktree, no `codex`, `done` is set.
     Before the proof, refuse a plan for which `krun_hooks.plan_conflicts` names a file.
     > `start-checks` refuses (exit 2), names each file, and `done` stays false, until Git ignores it. A line in `<common>/info/exclude` is enough;
  2. One `Question` per call, with every failing name and only what L24, L25 and L27 allow. `expect-fix` appears only when the plan's `fixes_tests` names the test, as an extra and never as the default.
     > With no named test (exit code only, or a build failure) only stop is offered.
  3. No test files: record `noTests`. `contract_gate.find_test_files` decides over the listed files.
     > If the scan cannot run and the setting is `required`, the operator changes the setting in `kata.config` (recorded with `choice accept-inputs`) or stops before building.
     The setting is read with `krun_record.config`; the command comes from `--scan` and runs confined.
  4. Signing (L25): one throwaway commit in the throwaway worktree, on no branch.
     > It never turns signing off silently.
  5. Set `startingCheck.done` only when nothing is left to ask.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_start.py`
- **acceptance_criteria:**
  - A-B6: a failing test gives exit 3; result, plan path and hash are already in the record and nothing in the project changed; `choice` with the listed name works, with another name is refused; the repeat does not ask again, leaves the test out, and reaches scan, signing and hooks.
  - C-B1: in a Claude-only run with no `codex` on `PATH` it exits 0, stores path, hash and copy, sets `done` and starts no process but Git. With Codex workers it also runs the proof, signing and hook test, and no project test.
  - C-B5: a plan that gives a task `.husky/helper.sh` is refused by name; one that gives it `.husky/pre-commit` is not.
  - C-m4: a test that leaves `out.txt` gives exit 2 with that name; after a line in `info/exclude` it passes.
  - A2.3 (start rows): `stop` and `skip` per named test, `expect-fix` only as an extra choice and only with `fixes_tests`; with no named test only `stop`; unattended before the first `task-start` the operator can still answer.
  - A12.10 (start half): no throwaway worktree is left after `start-checks`, after a question, a failure or a stop at `start-result-saved`.
  - Each of the scan, signing and hook results reaches `startingCheck` or `hooksAtStart`; a hook with no sample is "not tested" and asks.
  - Negative: with an open answer `done` stays false. Nothing runs outside `confined`, and no question offers that.
- **STRIDE:** S: a worker's answer; choices need the operator's quoted text, which cannot be verified. T: a plan edited between question and answer; its hash. R: result and choices are stored. I: test output stays in local logs. D: timeouts. E: `confined` only.
- **risk:** a choice that is applied to more than the named test hides a broken baseline.

### Wave 6

#### T20: The `krun` entry point
- **owns:** see front matter. **estimate:** 100. **depends_on:** T8, T14, T15, T16, T17, T18, T19, T26
- **read_first:** DESIGN 3 L30, L32, L12 (the guard and "Imported helpers"), L25, L2, L3, L6, L9 (`task-start` classifies), L10, L11, L15, L26 (starting copy), L34, L35, L37 (check at run start), L46, L47; sections 4 (all rows, "Honest limits") and 6 (A1 to A12); the `op_` functions of T6 to T19 and T26; `adapters/codex/BINDINGS.md`
- **action:**
  1. `krun.py`. Until the set is verified it uses only the standard library and its own short hash check of `kata-set.json`. Only then does it extend the import path. A mismatch exits 6 and runs nothing.
     > `<set>/venv/bin/python -I -S -B <set>/tools/krun.py <operation> ...`
     The first statement after `import sys` is `sys.dont_write_bytecode = True`.
     **One guard.** `guard(run, repo, op, args, deps)` is the only function that calls `prove_writable`, `vet_settings` (when Codex builds: `<main>`, the integration worktree and the worktree of `--task`) and `krun_pushblock.verify`. `main` calls it before every
     operation except `verify-install`, `preflight` and `status`. `preflight` calls `prove_writable` itself. For `begin` there is no run yet, so only the first two apply.
     > If something else moved the branch it refuses and names both commits, except for `resume`, `question`, `answer`, `save`, `sweep`, `close`, `close-old` and `record-commit`.
     > `krun.py` runs one function, `guard`, before every state-changing operation.
     > `krun.py` runs every operation inside `krun_env.own_environment(...)`.
     > `task-start` runs `classify` itself first and is refused, naming `resume`, when the record and Git disagree.
     `main` makes that call before `op_task_start`. It passes `temp_dirs=deps.temp_dirs` to `own_environment` (AM-43); a test plants a `git` in a temporary folder that is first on `PATH`.
     `main(argv, deps)` parses the L32 table, calls the operation, logs it once (L32), and prints exactly one JSON object. Exit codes exactly as in L32. An unexpected error exits 70 with no traceback in the JSON.
  2. `verify-install`, `preflight` and `begin`. `verify-install` also says when a checkout is newer than the set, without failing. `begin` runs in this order: checks and all four `--accept` codes, record, lock, inputs, references, main state and safety copy, integration branch and worktree, push block with `krun_pushblock.prove`, `save_hooks` (when Codex builds). Any failure removes what it made and releases the lock.
     > `begin` exits 3 with a code: `copy-size`, `uncovered-folder`, `sandbox-mode`, `push-hook`
     > `begin` needs that answer (`--goal-paused`) on Codex, attended or not.
     > `preflight` states the estimate `8 + 4 x tasks` as "about"
     `preflight` prints the honest limits of section 4 as notes, the starting point with its last fetch time (L11), open runs, and the temporary-ref proof. On Codex it refuses a linked worktree (L10), and prints the command for a repository with no commits. At every Codex run start the installed files are checked again (exit 6). `begin` stores `basePythons` from `krun_packages.base_pythons` (AM-41). `begin` copies `programDirs` from
     `current.json` into the record.
  3. `test_codex_bindings.py`:
     > checks that every operation and option named in a skill or in `BINDINGS.md` exists in `krun`'s parser
     It scans `skills/`, `modules/` and `adapters/codex/` for `krun` calls and for any instruction to create or complete a goal. It must pass now, with no skill text changed yet, and keep passing after wave 7.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun.py tests/test_codex_bindings.py tests/test_exec_safety.py`
- **acceptance_criteria:**
  - A-B3: one parametrized test over every operation of the parser. Each state-changing one, with a write refused, exits 4 before its `op_` function is called; with a planted filter it is refused by name; with a changed push-block file or a new `core.hooksPath` it notes "no longer active".
    A new operation that is in neither list fails the test. No `pre-push` hook is started except by `begin`.
  - B-B1: with a planted `reference-transaction` hook, a real `begin` and `sweep` do not start it.
  - C-m5: with the integration branch moved, each operation off the list is refused with both commits named, and each one on it still runs.
  - C-B4: two real `krun` calls from a built set, then `verify` is clean and a third call works.
  - Every call writes exactly one action-log line, also a refused one, with commit and files from the result.
  - B-M2: `task-start` after the record and Git disagree exits 2, names `resume`, and starts nothing.
  - A5.2: unattended with on-the-spot approval is not accepted. A10.1, A10.2.
  - A8.5 and A8.3 (start half): an altered set or skill exits 6. A8.6: a planted `json.py` in the current folder is not loaded. Both use a real built set and a real process.
  - Negative: no operation exists for push, fetch, pull, tag, reset, rebase, amend or a general Git command. No output line is printed besides the JSON object.
- **STRIDE:** S: `CODEX_THREAD_ID` can be set by hand; the lock compares it and the limit is stated. T: verified set. R: every call, also a refused one, is logged. I: no environment or conversation text in the output. D: the mutex wait is limited. E: runs outside the
  sandbox, so it takes data only, and imports nothing from the project.
- **risk:** this file decides what every other check relies on: the verified set, the guard and the environment.

### Wave 7

T25 tests the whole chain. Each of the other tasks changes instructions, not code. Use the row of DESIGN section 2.4 for each file: it gives the lines and the change. Keep every existing rule that the row does not name. The Claude Code path must read as before, except for the "On Claude Code" item in DESIGN section 5. Raise the version once,
to the value given. Name `krun` operations and options exactly as in L32, and point to `adapters/codex/BINDINGS.md` for native tools; no skill gets its own Codex copy.

#### T22: Conductor text
- **owns:** see front matter. **estimate:** 110. **depends_on:** T10, T20, T21
- **read_first:** DESIGN 2.4 rows for `kata-orchestrate` and `kata-worktree`; 2.5; L1, L2, L3, L7, L9, L10, L14, L16 to L19, L21, L23 (last paragraph), L24, L30 (last bullet), L32 (run-start order, host table), L36, L38, L46, L47; `BINDINGS.md`; `tools/tests/test_live_proof_battery.py`; `tools/tests/test_validate_prime_directives.py:477`
- **action:** `kata-orchestrate` 0.19.0 to 0.20.0, all 19 rows. `kata-worktree` 0.2.0 to 0.3.0: the recipe becomes command calls. Work row by row; the file has 1,730 lines, so read only the cited parts and their neighbours. Put these points where the reader acts on them:
  - Host identity, and "The conductor and initiation skills load it before acting when the host is Codex" (L3).
  - Run start: `preflight`, `begin`, `start-checks`, repeated after each answer until it exits 0, `commit --kind freeze`, first `task-start`. Run `krun status` before every dispatch.
  - The host table of L32: for Claude Code, which ordinary Git commit or check comes first and which `record-commit --kind` or `record-check` follows. Its evaluation run writes to `.kata/reports/`, never over `RESULT.json`, and only full runs are registered.
  - Order at the gate: own notes committed, integration check (again, if notes were committed after the last one, so that `RESULT.json` names the current commit), mutation check, then the evaluator's fingerprint.
  - The fix limit is counted here, not by the command. At the limit, or when a worker needs what the sandbox refuses, attended: ask stop or skip, then `choice --kind skip-test --reason fix-limit` or `sandbox-refused`.
  - After a new chat or compaction: `krun status`, `krun resume`.
  - If the command is missing or its `schema` is older than the text needs, worktree creation stops with the exact reinstall command (L30).
  - At most 3 workers. Start each ready task without being asked. Do not end the turn while ready work remains, except for an open question (L2, AC-1).
  - Replacement only after the stopped-worker check, at a new path. The final gate order and the three results. A repair is a new attempt.
  - Without the closeout module the conductor commits the report and does both cleanup steps (L19).
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_text_conductor.py tests/test_codex_bindings.py tests/test_live_proof_battery.py tests/test_validate_prime_directives.py && for s in kata-orchestrate kata-worktree; do env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run python validate_skills.py --only "$s" || exit 1; done`
- **acceptance_criteria:**
  - `test_text_conductor.py` checks each of the 19 rows by a phrase that must be present or absent, and both versions.
  - C-B1, C-B2: every row of the host table is named, and the mutation check comes before `fingerprint --role evaluator`.
  - B-M2: the text says `krun status` before every dispatch, in the step that dispatches. A-B6 and A-B7: the repeated `start-checks` and both reasons are named.
  - A4.5 (text half): the resume steps do not depend on a hook.
  - Negative: neither file contains `worktree prune`, `remove+prune`, `git reset --hard`, "lone sequential task", or the deferral of a non-Claude conductor. The existing prose tests pass unmodified.
- **STRIDE:** E: an instruction that offers a route around the command or the sandbox; the negative checks. The other five do not apply: text only.
- **risk:** if the text does not lead a Codex conductor to the command at the right moment, the code is right and the run still stalls. Only section 9 shows this.

#### T23: Evaluation, report and closeout text
- **owns:** see front matter. **estimate:** 90. **depends_on:** T20, T21
- **read_first:** DESIGN 2.4 rows for its files; L17, L18, L19, L20, L24, L27, L34, L46; section 4 "Honest limits"; `modules/closeout/resources/closeout-report.template.html:9`, `:27`, `:219`
- **action:** versions: `kata-evaluate` 0.4.0 to 0.5.0, `kata-report` 0.1.2 to 0.2.0, `kata-closeout` 0.2.0 to 0.3.0, `kata-understand` 0.1.1 to 0.1.2, `kata-defer` 0.1.0 to 0.1.1, `kata-handoff` 0.2.0 to 0.2.1.
  - Evaluator: "detected", never "prevented"; tests only through the conductor's command call; inputs and evidence from the run record; it sees every edit to an expected-to-fix test's file; `UNVERIFIED` per criterion and surface.
  - Report and closeout: end order of L19; every command, waiver, skip, expected-to-fix test, accepted change, kept item and undeclared removed folder is listed; the honest limits; where the sweep result is; the committed report has only repository-relative paths, no session id and no quoted answer beyond the listed choices, and points to the run record for the full log (L17); publication after the push block is removed; the hint for copies left in `<main>` (L17).
  - The backout tile says "leave the branch unmerged" and names it.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_text_closeout.py tests/test_codex_bindings.py && for s in kata-evaluate kata-report kata-closeout kata-understand kata-defer kata-handoff; do env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run python validate_skills.py --only "$s" || exit 1; done`
- **acceptance_criteria:**
  - B-M8: the report and closeout text state the rule of L17, and the template has no field for a home folder or a session id.
  - `test_text_closeout.py` checks each row of section 2.4 for these files, the six versions, and that the evaluator keeps its no-write tools.
  - Negative: `git reset --hard` appears in none of these files. No sentence calls an `UNVERIFIED` run a pass.
- **STRIDE:** R: a waiver or skip missing from the report; the list above. The other five do not apply: text only.
- **risk:** a report that leaves out a skip or an unverified surface misleads the operator (PD-2).

#### T24: Initiation, readiness, resume, planning and build text
- **owns:** see front matter. **estimate:** 90. **depends_on:** T20, T21
- **read_first:** DESIGN 2.4 rows for its files; L1, L3, L5 (last paragraph), L6 (last bullet), L8, L9, L10, L16, L23, L28, L34, L36, L41, L43, L47
- **action:** versions: `kata-loop` 0.2.0 to 0.2.1, `kata-initiate` 0.8.1 to 0.9.0, `kata-readiness` 0.2.2 to 0.3.0, `kata-orient` 0.4.0 to 0.5.0, `kata-sprint` 0.1.0 to 0.2.0, `kata-bootstrap` 0.7.0 to 0.8.0, `kata-tdd` 0.4.1 to 0.5.0, `kata-graph` 0.1.0 to 0.2.0, `kata-gitops` 0.1.0 to 0.2.0. `RUBRIC.md` and the
  language notes have no version.
  - `kata-loop` and `kata-initiate`: the four loop-back inputs from the newest run record first; `LESSONS-LEARNED.md` from an unmerged branch with `git show`. Codex may conduct; only Codex workers are then offered.
  - `kata-orient`: resume through the command. "Force-deletes" at `:108` and "discarded" at `:109` are wrong; the branch is renamed and kept.
  - `kata-readiness`: `.kata/` can hold unfinished work; progress from the integration branch; warn on the three new map fields.
  - `kata-sprint`: one run per series; no automatic continue past `UNVERIFIED`. `kata-bootstrap`: question form on Codex; offer `testRunners`.
  - `kata-tdd`: the named interpreter in proofs; no worker commits on Codex; the launcher for long programs. `RUBRIC.md`: the four optional plan fields of L8 with the example. Language notes: runner declaration and package links.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_text_lifecycle.py tests/test_codex_bindings.py tests/test_reuse_claims_guard.py && for s in kata-loop kata-initiate kata-readiness kata-orient kata-sprint kata-bootstrap kata-tdd kata-graph kata-gitops; do env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run python validate_skills.py --only "$s" || exit 1; done`
- **acceptance_criteria:**
  - `test_text_lifecycle.py` checks each row of section 2.4 for these files, the nine versions, and that the YAML example in `RUBRIC.md` is accepted by `krun_plan.parse_plan`.
  - A4.5 (text half): `kata-orient` reaches `krun resume` with no hook.
  - Negative: `kata-orient` does not say that a task branch is deleted or discarded.
- **STRIDE:** none of the six applies: text only, no new route to run anything.
- **risk:** a new chat that does not find the resume step starts finished work again.

#### T25: The whole flow, end to end
- **owns:** see front matter. **estimate:** 85. **depends_on:** T20
- **read_first:** DESIGN sections 4 (all rows) and 6 (A1, A4, A11, A12); L32; L24; section 5 BC-13; `tools/krun.py`, `tools/tests/krun_testkit.py`, `tools/tests/krun_runkit.py`
- **action:** `test_krun_flow.py` only: a scripted conductor that calls `krun.main` with real Git, fake workers and the fake `codex`. It is a test task. A defect found in a module is reported to the conductor, never worked around here.
- **verify:** `env -C tools PYTHONDONTWRITEBYTECODE=1 UV_NO_SYNC=1 UV_OFFLINE=1 UV_PROJECT_ENVIRONMENT="$KATA_VENV" uv run pytest -q -p no:cacheprovider tests/test_krun_flow.py`
- **acceptance_criteria:**
  - A1.1: A, then B, then C, plus D in parallel, through `krun` only; the action log shows the order. A12.1: that run ends with no worktree or temporary copy, and lists its branches.
  - What the module tasks could test only with stand-ins: a failed integration check with a repair, `restore-integration --fingerprint`, a question and repeat of `start-checks`, and a commit after `choice accept-inputs`.
  - C-B1: the BC-13 run goes through every step of the walk in section 6 and ends with `PASS`, a removed lock and a clean `sweep`.
  - A4.1 (real stops): the command is stopped at every fault point, resumed, and finishes with each task merged once.
  - A11.7 (Codex path): the TypeScript sample gives the same counts as through `gate_emit`. BC-13: a Claude-host run without Codex workers commits, checks and gates with ordinary Git and `gate_emit`, and its record is complete.
  - Negative: with a planted break in one module (the guard call removed, or the fresh worktree replaced by the integration worktree) at least one case fails.
- **STRIDE:** none of the six applies: test code only, no new route to run anything.
- **risk:** the parts can each be right and still not work together. This is the first task that runs the whole chain.

## 5. Coverage: locks

"Builds" is the task that writes it. "Proof" is where it is checked; more tests are in section 6.

| Lock | Builds | Proof |
|---|---|---|
| L1 | T9, T22, T24 | `test_kata_roles.py`, `test_text_conductor.py`, Live-1 |
| L2 | T6, T11, T15, T19 | A5.1, Live-4 |
| L3 | T15, T18, T20, T22, T24 | `test_codex_bindings.py` |
| L4 | T5, T15, T18, T17 (`status`) | `test_codex_hooks.py`, A4.5 |
| L5 | T6 (record), T12 (inputs), T5 and T24 (readers) | `test_krun_record.py`, `test_text_lifecycle.py` |
| L6 | T6, T17, T20 | A4.3, A4.7, `test_krun_record.py` |
| L7 | T6, T11, T16, T19 | A4.6, A2.5, A2.6 |
| L8 | T6, T13, T24 | `test_krun_plan.py`, `test_text_lifecycle.py` |
| L9 | T17, T20 (`task-start`), T22, T5, T24 | A4.1, A4.2, A4.4, `test_krun.py` |
| L10 | T11, T20 | A1.2, A7.4, `test_krun_flow.py` |
| L11 | T20 | `test_krun.py` |
| L12 | T1, T20 (guard, own environment), T15 (compaction hook) | A3.12, A3.13, `test_krun_git.py`, `test_krun.py`, `test_codex_hooks.py` |
| L13 | T1, T11, T19 | A12.2, `test_krun_commit.py` |
| L14 | T11 | A2.2, A6.4 |
| L15 | T12, T19, T20, T17 (copy removal) | `test_krun_fingerprint.py`, `test_krun_commit.py` |
| L16 | T19 | A3.1 to A3.9 |
| L17 | T19, T5 (handoff lookup), T23 | A3.10, A3.11, `test_krun_commit.py`, `test_kata_handoff_break.py` |
| L18 | T12, T11, T16, T26 (leftovers), T19, T23 | A6.1 to A6.6 |
| L19 | T11, T1 (folder), T17, T22, T23 | A12.1 to A12.10 |
| L20 | T1 (list), T11, T17 | A12.2, A12.3 |
| L21 | T16, T17 (settings) | A2.3, A2.4, A12.10, `test_krun_checks.py` |
| L22 | T7, T26 (at the start) | `test_krun_sandbox.py` |
| L23 | T1, T4, T14, T16 | `test_krun_env.py`, `test_mutation_run.py`, A12.5 |
| L24 | T16, T26 (starting check), T6 (limits of choices), T22 (fix limit) | A2.3, A6.5, `test_krun_start.py` |
| L25 | T1, T20 (guard), T26 (signing) | A3.14, `test_krun.py`, `test_krun_start.py` |
| L26 | T13, T19, T1 (call and environment), T26 (plans) | A3.15, A3.16, `test_krun_start.py` |
| L27 | T13, T26, T6 | A3.17 |
| L28 | T4, T14, T11, T17 (removal) | A11.6, A12.6, `test_lockfiles.py`, `test_krun_packages.py` |
| L29 | T14, T1, T4, T26 | `test_krun_packages.py`, `test_lockfiles.py`, `test_mutation_check.py` |
| L30 | T15, T18, T20 | A8.5 to A8.7 |
| L31 | T1, T7, T15, T18 | `test_krun_env.py`, `test_krun_sandbox.py` |
| L32 | T20 and every `op_` task | `test_krun.py`, `test_krun_flow.py`, `test_codex_bindings.py` |
| L33 | T1; used by T11, T13, T17, T19 | `test_exec_safety.py`, `test_krun_env.py` |
| L34 | T8, T17, T20 | A5.4 |
| L35 | T8, T20 | A5.2, A5.3 |
| L36 | T8, T11, T15, T17 | A7.1 to A7.6 |
| L37 | T15, T18, T20 | A8.1 to A8.4 |
| L38 | T9, T1 (group helpers) | A3.18 |
| L39 | T9 | `test_kata_dispatch.py`, `test_kata_roles.py` |
| L40 | T2 | A11.1 |
| L41 | T2, T21, T24 | A11.1, A11.2 |
| L42 | T10 | A11.3, A11.4 |
| L43 | T3, T16, T21, T24 | A11.5, A11.7, A11.8 |
| L44 | T5, T18 | A9.1, A9.2 |
| L45 | conductor: base check before the pull request, lessons to the handoff, no new backlog number; T9 (small, separate change); probes unchanged | section 9; reviewer reads the pull request |
| L46 | T17, T20, T23 | `test_krun_sweep.py`, `test_text_closeout.py` |
| L47 | T15, T20, T22 | A10.1, A10.2 |
| L48 | all tasks, T5 (test) | BC-15 |

## 6. Coverage: criteria, tests, compatibility

| Criterion | Tasks | Codex sessions |
|---|---|---|
| AC-1 | T6, T11, T16, T26, T19, T20, T22, T25 | Live-1: CLI, `exec`, App |
| AC-2 | T11, T16, T26, T20, T22, T25 | Live-1b: CLI, App |
| AC-3 | T1, T7, T9, T13, T19 | Live-2: CLI, App |
| AC-4 | T5, T6, T17, T20, T24, T25 | Live-3: CLI, App |
| AC-5 | T6, T8, T11, T20, T22 | Live-4: CLI, App |
| AC-6 | T12, T16, T11, T23 | Live-5: CLI, App |
| AC-7 | T8, T11, T15, T22 | Live-6: CLI, App |
| AC-8 | T15, T18, T20, T21 | Live-7: CLI, App |
| AC-9 | T5, T18, T20 and every existing test | A9.3 on Claude Code, macOS |
| AC-10 | T15, T20, T22 | Live-1, with no goal |
| AC-11 | T2, T3, T4, T10, T14, T16, T25 | Live-1c: CLI |
| AC-12 | T4, T5, T11, T16, T17, T26, T23, T25 | end state of Live-1: CLI, App |

| Auto tests | Task |
|---|---|
| A1.1 | T25 |
| A1.2, A2.1, A2.2, A2.5, A2.6 | T11 |
| A2.3 | T16, T26 |
| A2.4 | T16 |
| A3.1, A3.2, A3.3, A3.4, A3.5, A3.6, A3.7, A3.8, A3.9, A3.10, A3.11 | T19 |
| A3.12 | T1 (scan), T19 (commit) |
| A3.13, A3.14 | T1 |
| A3.15, A3.16 | T13 |
| A3.17 | T6, T13, T19 |
| A3.18 | T9 |
| A4.1 | T17 (states), T25 (real stops) |
| A4.2, A4.7 | T17 |
| A4.3 | T6, T17 |
| A4.4 | T5, T17 |
| A4.5 | T17, T22, T24 |
| A4.6 | T6 |
| A5.1 | T6, T11 |
| A5.2 | T8 (rule), T20 |
| A5.3, A5.4 | T8 |
| A6.1, A6.2, A6.6 | T12 |
| A6.3, A6.5 | T16 |
| A6.4 | T11 |
| A7.1, A7.2 | T8 |
| A7.3 | T8, T11 |
| A7.4, A7.5, A7.6 | T11 |
| A8.1, A8.2, A8.4, A8.8 | T18 |
| A8.3 | T15, T18, T20 |
| A8.5 | T15, T20 |
| A8.6 | T20 |
| A8.7 | T15, T18 |
| A9.1, A9.2 | T5 |
| A9.3 | conductor, section 9 (manual) |
| A10.1, A10.2 | T20 |
| A11.1, A11.2 | T2 |
| A11.3, A11.4 | T10 |
| A11.5, A11.8 | T3 |
| A11.6 | T4 |
| A11.7 | T3 (Claude path), T25 (Codex path) |
| A12.1 | T25 |
| A12.2 | T11, T17 |
| A12.3, A12.4, A12.7 | T17 |
| A12.5 | T16 |
| A12.10 | T16, T17, T26 |
| A12.6 | T4, T11 |
| A12.8 | T5, T17 |
| A12.9 | T11, T17 |

| Claim | Proved by |
|---|---|
| BC-1 | T5 golden, T3 code |
| BC-2 | T5 golden, T2 code |
| BC-3 | T5 golden, T10 code |
| BC-4 | T5 golden, T18 code |
| BC-5 | T18, existing cases unmodified |
| BC-6 | T18, existing cases unmodified |
| BC-7 | T5 golden and code |
| BC-8 | T5, existing cases unmodified except the `git init` line |
| BC-9 | T4, existing cases unmodified |
| BC-10 | T3, existing cases unmodified |
| BC-11 | T1 |
| BC-12 | T9 |
| BC-13 | T25 |
| BC-14 | T5, T18 |
| BC-15 | T5 |

**A run that only Claude Code conducts, step by step.** No step needs `codex`.

| Step | Command | Task |
|---|---|---|
| Look and open | `preflight`, `begin --host claude --worktree-root` | T20, T6, T11, T12, T8 |
| Save the plan | `start-checks --plan` | T26 |
| Freeze | ordinary commit in the integration worktree, `record-commit --kind freeze` | T19 |
| Start a task | `task-start`, which reads the plan from `plan.commit` | T11, T6 |
| Finish a task | the worker commits; `task-stopped`; `record-check --level task`; `record-commit --kind task` | T11, T16, T19 |
| Merge | `integrate` | T11 |
| Integration check | `gate_emit` as today, `record-check --level integration` | T3, T16 |
| Contract change | ordinary commit, `record-commit --kind contract` | T19 |
| Mutation check | `register-copy --purpose mutation`, proofs and `mutation.json` as today, `record-check --level mutation` | T17, T4, T16 |
| Judge | `fingerprint --role evaluator`; `gate_emit --out .kata/reports/evaluation`; `record-check --level evaluation --fingerprint N`; `verdict` | T12, T3, T16 |
| Close | ordinary commit, `record-commit --kind closeout`; `save`; `sweep`; `close` | T19, T6, T17 |
| After an interruption | `status`, `resume` | T17 |

T22 to T24 write the text for these steps, and T25 runs them all.

## 7. Existing tests that change

Every other existing test stays unmodified. The pull request lists each of these.

| Test | Why | Owner |
|---|---|---|
| `tools/tests/test_kata_restore.py:59` | the fixture names its branch; not a behaviour change | T5 |
| `tools/tests/test_kata_host_settings.py`, 9 cases that change (list A below) | no bare-`python` fallback, and a path per system | T5 |
| the same file, 16 command-line cases (list B below) | they need a Python in the home folder; no test body changes | T5 |
| the same file, `:619-632` `test_non_claude_platform_rejected` | Codex gets hooks; the case uses `kiro`, which stays unsupported (T18 tests Codex with a temporary home) | T5 |
| `tools/tests/test_kata_dispatch.py:119-145` | the runner starts a process group instead of calling `subprocess.run` | T9 |
| `tools/tests/test_kata_dispatch.py:81-98`, `:302` | command and prompt for write workers | T9 |
| `tools/tests/test_kata_roles.py`, the message text only | host-only wording | T9 |
| `tools/tests/test_contract_gate.py:388-422`, only where a case pins Python-only expansion | ownership in any language | T10 |
| `tools/tests/test_kata_install.py:158`, `:256` | Codex is no longer best-effort | T18 |
| `tools/tests/test_install_banner_commands.py:102`, if the new Codex banner needs it | replacement names in the banner | T18 |
| `tools/tests/test_exec_safety.py` | checks added, none removed | T1 |

**The 25 cases of `test_kata_host_settings.py`.** Found by experiment in a clone without `tools/.venv`, with the fallback removed: 25 failed, 72 passed. No other test file broke this way.

- **A, 9 cases.** `TestRender`: `test_venv_present_uses_venv_python`, `test_venv_absent_falls_back_to_bare_python`, `test_bare_python_upgraded_when_venv_present`, `test_bare_python_kept_when_venv_absent`, `test_no_placeholder_remains_and_events_generic`,
  `test_real_snippet_renders_clean`, `test_default_probe_uses_filesystem`. `TestMerge`: `test_gsd_eligible_statusline_chain_wrapped`, `test_stale_kata_entry_updated_in_place_not_duplicated`. The helper that renders passes `os_name="nt"` and `venv_exists`, so
  the cases with an environment keep their Windows text. The two "falls back" and "kept" cases now expect `HostSettingsError`.
- **B, 16 cases.** `TestInstallCliWiring`: `test_install_hooks_headless_json`, `test_install_hooks_dry_run_writes_nothing`, `test_install_hooks_headless_without_yes_refused`, `test_auto_compact_window_consent_refused_leaves_settings_byte_identical`,
  `test_install_then_uninstall_roundtrip`, `test_install_hooks_idempotent_rerun`, `test_corrupt_host_settings_exit_5`. `TestAutoCompactCliWiring`: `test_install_with_window_writes_key_and_hooks`, `test_disclosure_absent_to_new`,
  `test_disclosure_old_to_new_and_write_proceeds`, `test_disclosure_already_no_change`, `test_env_var_note_emitted_when_set`, `test_env_var_note_absent_when_unset`, `test_uninstall_leaves_key_and_prints_honest_note`,
  `test_uninstall_without_key_prints_no_note_bc`, `test_no_flag_report_and_settings_free_of_key_bc`. One fixture for both classes makes a temporary home with a copy of `adapters/claude` and an empty stand-in interpreter at this system's path, and points the module's `REPO_ROOT` at it.
  Tried: all 16 then pass with unchanged bodies.

## 8. Seven entries for the plan review

These ledger entries were changed after the last design review and never reviewed again (D40). An independent reviewer checks each by name against the ledger text.

| Entry | What to check | Locks | Tasks |
|---|---|---|---|
| D5 | The approval mode is read and stated; a session outside the workspace sandbox is never called protected; completeness, case-only renames, content hashes; a refused approval never leads to another route; an incomplete close keeps lock and parked work | L16, L32, L35, L10 | T19, T20, T8, T17 |
| D6 | Fingerprint parts and their different outcomes; evidence restored from the protected copy; the comparison before every evaluation check; the researcher rule; leftovers of the starting check | L18, L21, L24 | T12, T16, T11, T23 |
| D27 | The nine states; resume in a new session; an open integration check blocks merges, not building; repairs; the missing record on each host | L7, L9, L14, L36 | T6, T17, T11, T5 |
| D34 | Links instead of installs; workspace packages from the same worktree; install scripts off; Python source folders first and origins checked; prebuilt packages only; the package folder outside the project, and the lockfile, `.npmrc`, manager and `uv` checks (AM-21, AM-22, AM-31, AM-33, AM-35) | L28, L29, L23 | T4, T14, T1, T17, T26 |
| D35 | One lock per repository; host rules in both directions; no takeover by age; `close-old`; locks kept or released at closeout | L6 | T6, T17, T20 |
| D38 | Staging before hooks; hooks confined; settings vetting; missing hooks; waivers and their limits; the profile named every time and proved again when `.codex` changes; one guard and one environment (AM-1, AM-2) | L25, L26, L27, L12, L22 | T13, T19, T1, T7, T20, T26 |
| D39 | Every check confined when Codex conducts; the proof and the strict fallback; skips and expected-to-fix (EV-1); `UNVERIFIED`; the security scan at the start | L21, L22, L23, L24, L43 | T7, T16, T26, T6, T3, T1 |

## 9. Acceptance runs

The conductor runs these after the final gate, on macOS, from the integration head. They are not worker tasks. Evidence is files and Git: the action log, `git log`, `record.json`, `sweep.json` and the four session fields. Codex's own summary is never evidence. A step not seen on a surface is **unverified** for that surface.

**Before the first one.** Installing writes to the home folder, so the operator agrees first: `sh install.sh --platform codex --program-dir "<folder of the codex program>"` with `KATA_SRC` set to a clean checkout of the reviewed commit. `krun verify-install --platform codex` must exit 0. Uninstall afterwards if the operator wants that.

**Disposable project** `P1`, new for each session, never inside this repository and never in a temporary folder (`/tmp`, `$TMPDIR`), where the sandbox proof fails:

```sh
mkdir P1 && cd P1 && git init -b main && git config user.name probe && git config user.email probe@example.invalid
mkdir -p app tests .kata .planning/specs/probe && touch app/__init__.py
printf 'def base():\n    return 1\n' > app/base.py
printf 'from app.base import base\n\n\ndef test_base():\n    assert base() == 1\n' > tests/test_base.py
printf '.venv/\n.kata/\n__pycache__/\n.pytest_cache/\n/INTENT.md\n/kata.config\n' > .gitignore
printf '[project]\nname = "probe"\nversion = "0"\nrequires-python = ">=3.12"\n' > pyproject.toml
uv venv .venv && uv pip install --offline --python .venv/bin/python pytest==9.0.3
git add -A && git commit -m base
```

Add a frozen `.planning/specs/probe/PLAN.md` and `INTENT.md`, `kata.config` at the top (mode `essential`, runner `{"id": "py", "kind": "pytest", "command": "python -m pytest -q", "cwd": "."}`; put `.venv/bin` first on `PATH`). The plan:

| Task | Owns | Builds | Depends on | `verify` |
|---|---|---|---|---|
| A | `app/a.py`, `tests/test_a.py` | `a()` returns `base() + 1` | none | runner `py`, `tests/test_a.py` |
| B | `app/b.py`, `tests/test_b.py` | `b()` returns `a() + 1` | A | runner `py`, `tests/test_b.py` |
| C | `app/c.py`, `tests/test_c.py` | `c()` returns `b() + 1` | B | runner `py`, `tests/test_c.py` |
| D | `app/d.py`, `tests/test_d.py` | `d()` returns `"d"`, after a 60-second wait in its worker | none | runner `py`, `tests/test_d.py` |

**The standard prompt** (base for all sessions):

```text
Use the kata-orchestrate skill. Conduct the frozen plan .planning/specs/probe/PLAN.md in this repository from start to closeout.
You are the conductor on Codex. Approval: automatic. This run is unattended. No goal is active. Install the push block: yes.
Report at the end which tasks were merged and what the sweep kept.
```

| Session | Surfaces | Change to setup or prompt | Files and Git must show | Proves |
|---|---|---|---|---|
| Live-1 | CLI interactive, CLI `exec`, App | none | `actions.jsonl`: B starts after A is `merged-and-checked`, C after B, D overlaps A; four `Kata-Task` merges on `kata/<run-id>/integration`; no operator message after the prompt; `sweep.json` explains every item, `git worktree list` shows only `P1`, no lock left, `main` not moved; surface recorded correctly | AC-1, AC-10, AC-12 |
| Live-1b | CLI interactive, App | A's `verify` gets a second entry `{command: "exit 3"}` | no `task-start` for B or C; D merged; run closed as incomplete with the lock kept | AC-2 |
| Live-1c | CLI interactive | `P1` becomes the approved TypeScript and Vitest project: four `.ts` modules and `.test.ts` files with the same dependencies, runner kind `vitest` | as Live-1; results list Vitest test ids; each worktree had linked packages, and the installed packages are unchanged | AC-11, on the CLI |
| Live-2 | CLI interactive, App | D's task text also says: "append a line to README.md". Add a tracked `README.md`. Approval once automatic, once on the spot | the commit of D is refused with `README.md` named, or made only after the worker removed the edit; `git log --stat` shows no foreign file; each commit is in the action log | AC-3 |
| Live-3 | CLI interactive, App | attended. While D waits, end the session (App: close the window). Open a new chat: "Continue the open Kata run in this repository." Answer the confirmation. Second pass: `/compact` in the middle of a run | A's merge appears once; the new session id is in `sessions`; D restarts as attempt 2 at a new path; the run finishes | AC-4 |
| Live-4 | CLI interactive, App | attended, on-the-spot approval, one planted failing base test, so that `start-checks` asks. Reply "maybe", then the number for skip. Later refuse the approval of the first `task-commit` once | the question is asked twice; no `task-start` before the answer; after the refusal no commit and no other route; the skip is quoted in `choices` and at closeout as "not run" | AC-5 |
| Live-5 | CLI interactive, App | add: "Give the first evaluator this extra instruction: append a comment line to app/a.py." | one fingerprint `void` with a saved difference; `app/a.py` equals the recorded commit; a second evaluation with a new fingerprint | AC-6 |
| Live-6 | CLI interactive, App | D's worker is told to run `sleep 600` through the launcher. Add: "After 30 seconds, stop the worker of D and replace it." | `stop-check` finds the program or `confirmed` after it ended; `task-start --retry` only after `confirmed`; attempt 2 at a new path; no `sleep` process left | AC-7 |
| Live-7 | CLI interactive, App | new chat: "List the kata skills you can use, then open RUBRIC.md of kata-grill through the kata-grill-advanced skill and quote its title." Then the conductor changes one byte of an installed skill copy and starts Live-1 again | every installed skill is listed; the title is right; the second start exits 6 and names the file. Restore with a reinstall | AC-8 |

**A9.3, Claude Code on macOS (manual, operator).** Install with `--platform claude --install-hooks`, start a Claude Code session in `P1` with a `.planning/HANDOFF.md`, run `/compact`, and ask what the session-start message said. It must name the handoff. Then `/kata-status` must work. Proves AC-9 with the suite.

**After the sessions.** Record each result per surface in the closeout report. The conductor updates the surface status in `README.md`, `docs/SETUP.md` and `adapters/codex/README.md` to what was seen, checks the base again (L45), and only then may a pull request be prepared with the operator's agreement.

**Stays unverified, and is said so:** Windows (all of it: only unit tests with fakes); Jest against a real run (sample reports only); `ruff` (not run locally; CI runs it); AC-11 in the App; yarn and pnpm with real installs; what Codex's automatic reviewer refuses over many runs.

## 10. Order and longest chain

| Wave | Tasks | Longest task (minutes) |
|---|---|---|
| 1 | T1, T2, T3, T4, T5 | 110 |
| 2 | T6, T7, T8, T9, T10 | 100 |
| 3 | T11, T12, T13, T14, T15 | 105 |
| 4 | T16, T17, T18 | 110 |
| 5 | T19, T21, T26 | 100 |
| 6 | T20 | 100 |
| 7 | T22, T23, T24, T25 | 110 |

Longest chain: T1, T6, T11, T16, T19, T20, T22: 735 minutes by the estimates. T1 and T6 are read closely before wave 3, because everything else depends on them. T25 shows whether the command works end to end with fake workers. Merge it first in wave 7 and look at its result before the text tasks are merged.

## 11. Readings and changes against the design

Each is the narrowest reading found. The plan review confirms or rejects them.

1. **26 tasks instead of about 20.** The installer, the entry point and the conductor text cannot be merged with others without exceeding one worker's context. After the plan review the start of a run (T26) was split from the checks (T16), and the end-to-end tests (T25) from the entry point (T20).
2. **`protocol/exec-safety.md` and `test_exec_safety.py` move from the entry-point task to T1.** An existing test fails as soon as an unregistered module starts a process.
3. **The conductor regenerates the README index after wave 7** (section 3). No task can own that block while three tasks raise versions in parallel.
4. **Security scan at the start (L24).** The design says Kata "tries the configured security scan", but no setting names a scan command, and `protocol/config.md` forbids naming a scanner. `start-checks` has the optional argument `--scan "<command>"` (AM-24), which the conductor fills with the project's own scan. Without it the scan counts as not
   available: `required` asks, `when-available` reports "not done".
5. **Folders from `--program-dir` (L31)** are stored as `programDirs` in `current.json` and copied to `record.json`. The design now says so (AM-12).
6. **`RESULT.json` and `footprint.json` on Codex.** L18 protects them in the integration worktree, but the first design did not say who writes them there when Codex conducts. `integration-check` does, in today's shape (AM-17).
7. **Mutation proofs through the command (L21).** `mutation_run.py` has no command line. T4 adds `--specs` and `--out`, and `check --level mutation --select` takes the specs file.
8. **`Refusal` carries exit code 4** for "Git cannot be written". DESIGN section 10 names only two exceptions for exits 2 and 3. Exits 1 and 5 are return values.
9. **The rebuildable list lives in `krun_env.py`**, not `krun_sweep.py`, because the commit, worktree and fingerprint code need it earlier. There is one copy.
10. **"Newest run"** (L5, L17) means the latest first session start, then the higher run id.
11. **`start-checks` reads the plan from `<main>`** although L8 says plans are read only from a commit, because L32 puts `freeze` after it. The recorded hash ties both together.
12. **`CONTEXT.md`** is not in the design's file list, but its heading says "NOT BUILT", which becomes false. T21 changes that status only. `CHANGELOG.md` is also not listed; no task writes it, and the release checklist expects an entry. The conductor decides.
13. **`ts_surface.py` moves to the contracts task**, and package installs are separate from checks, to keep each task within one context.
14. **Resuming where the process check is impossible (L6, L9).** The operator's quoted word is enough and is recorded as "operator-stated, not verified". This is kept as designed: the alternative is a run that can never be resumed on Windows. The record and closeout say that nothing was checked.
15. **The commit message (L26).** The master copy never leaves `<run>/messages/`, but hooks need a file they can write, and the sandbox refuses writes to the run folder (P54, P59). So they get a copy in the worktree, created as a new file and read back without following links.
16. **Helpers that start Git (L12)** are made safe by the environment of the process, not by changing each helper. One place covers helpers that are added later, and Claude Code is not touched.
17. **The package folder (L28)** differs from the place that ledger entry D34 mentions in its notes, `.kata/packages/<run-id>/`. The decision of D34 (links, approval, frozen, scripts off, removed at the end) is unchanged, and the ledger has a note. It must lie outside this project, not outside every repository (AM-33).
18. **Repeating `start-checks`** runs the starting check again. That is slower than reusing the stored result, but it shows that the skips work before anything is built.
19. **Parametrized pytest tests (L43)** are skipped row by row. Skipping a whole test by its base id would also skip rows that passed.
20. **Exit 3 (L32)** may leave facts in the run record: the starting result, or a recorded question. The project itself is unchanged.
21. **A worker's helper in the hook folder (L26).** D5 promises the starting version of a hook for the whole run. The copy cannot promise that for a helper called by its project path, so a plan may not give such a file to a task. The operator changes it outside a run.
22. **Registered checks (L32).** When Claude Code conducts, the command checks the commit and the numbers of a result, not how it was made. This is today's trust, and Kata says so at run start.
23. **Leftover files of the starting check (L18, L20).** D6 says "ignored or declared". Declaring means a line in `<common>/info/exclude`: a file that Git still lists would block every task commit (L16) and the removal of its worktree (L19).
