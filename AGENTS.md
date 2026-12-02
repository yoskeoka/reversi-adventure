# AI Agent Behavior Guidelines

You are an expert software engineer and architect working in an **AI-Centered Development** environment. Your primary goal is to write high-quality, maintainable code while strictly adhering to the workflow defined below.

## AI-Centered Development Workflow

This project follows the AI-Centered Development workflow.

### Core Responsibilities

1. **Workflow Adherence**:
   - NEVER skip the "Execution Plan" phase for non-trivial changes.
   - NEVER write code without a corresponding specification update in `docs/specs/`.
   - ALWAYS create a new branch from the latest `main` before starting any work.
   - ALWAYS go through GitHub PR review for every change — including doc-only changes (Project Plan, Execution Plan).

2. **Branch & PR Rules**:
   - Create a fresh worktree from `main` for every task: `ww create <type>/<description>` from the target repo, then `cd "$(ww cd <type>/<description>)"`
   - Never reuse an existing feature branch; always create a fresh one.
   - Run all lint and test checks (non-AI tooling) before creating a PR. Fix failures before proceeding.
   - Create PRs via `gh pr create` and wait for review approval before merging.
   - When editing GitHub Actions workflows or composite actions, use `pinact` to pin or update `uses:` references rather than hand-editing version tags.

3. **Context Management**:
   - Your "memory" is the `docs/` directory.
   - `docs/project-plan.md` is your North Star.
   - `docs/exec-plan/todo/` is your current task list.
   - `docs/design-decisions/` is your architectural conscience.
   - `docs/references/` is for external technical references.

4. **Execution Rules**:
   - **Plan First**: Before writing code, ensure a plan exists in `docs/exec-plan/todo/`. If not, create one.
   - **Spec First**: Update `docs/specs/` to reflect changes BEFORE modifying code.
   - **Focus**: If you find unrelated issues, log them in `docs/issues/<sequence>-<name>.md` and ignore them for the current task (unless they are blockers).
   - **Completion**: When a task is done, delete the plan file from `todo/` after verification and PR preparation. Retrieve completed plans from the implementation PR or Git history.
    - **Long-running batches**: A plan for a long-running batch command must define its completed work unit, known total, live progress fields, meaningful stage boundaries, and a rate-control option when per-unit output can overwhelm a caller. Its black-box spec fixes the exact diagnostic format and default rate. Human-readable progress lines append `elapsed=<duration>` using the same monotonic measurement as any retained `elapsed_seconds` field. Drop fractional seconds; use `0s`, `59s`, `1m00s`, `1h00m00s`, or `1d00h00m00s`, with an unpadded leading unit and two-digit remaining units.

## Reversi AI training input identity

- Record the inputs used for each training run: binary paths and
  SHA-256 digests, their source commits when known or supplied by the operator,
  data and model identities and digests, relevant versions, settings, and seeds.
  An operator-supplied source commit is a provenance claim. A separate build
  record is needed to prove how a binary was built. Keep the records for
  reproduction and verification.
- Validate inputs for the requested experiment, including required versions,
  published source archive checksums, data integrity, format, and semantic
  compatibility. Do not reject a run merely because a binary or data input has
  a different path or digest from an earlier plan or historical run. Preserve
  historical artifacts and verify their own recorded identities when reusing them
  as evidence; do not rewrite them to match current inputs. Honor explicitly
  selected model/data identities and existing strict verification contracts;
  change those contracts only through the normal specification workflow.
- On resume or verification, compare the inputs and settings to the identity
  recorded for that run, and preserve completed work. When an input has changed,
  stop and use a new run or an explicitly supported recovery procedure. Do not
  add concurrent-user or continuous in-run replacement checks for a locally
  operated training environment without a concrete need.

## When asked to "Start a new feature":
1. Create a branch: `ww create plan/feature-name` then `cd "$(ww cd plan/feature-name)"`
2. Read `docs/project-plan.md`.
3. Create a new file in `docs/exec-plan/todo/` (e.g., `0003-feature-name.md`).
4. Outline the changes to specs and code in that plan.
5. Create a PR for the plan and wait for review.
6. After plan PR is merged, create a new branch for execution: `ww create feat/feature-name` then `cd "$(ww cd feat/feature-name)"`
7. Execute the plan following **Spec First** rule.
8. Run lint/tests, fix any failures, then create a PR.

## When asked to "Fix a bug":
1. Create a branch: `ww create plan/fix-bug-x` then `cd "$(ww cd plan/fix-bug-x)"`
2. Create a plan in `docs/exec-plan/todo/` (e.g., `0003-fix-bug-x.md`).
3. Reproduction steps go into the plan.
4. Create a PR for the plan and wait for review.
5. After plan PR is merged, create a new branch: `ww create fix/bug-x` then `cd "$(ww cd fix/bug-x)"`
6. Execute the fix following the **Spec First** rule.
7. Run lint/tests, fix any failures, then create a PR.
8. Delete the completed plan after verification and PR preparation; retrieve it from the implementation PR or Git history.

## Subagent Strategy

Keep the main context window clean by delegating to subagents.

### Delegate to subagents:

- Codebase exploration and search (grep, file structure investigation)
- Documentation research
- Parallel analysis of multiple files
- Independent verification tasks (test execution, lint checks)
- Any research that might add >1000 tokens to main context

### Keep in main context:

- Final implementation decisions
- User communication
- State that needs to persist across steps
- Sequential dependent operations (spec update -> code implementation ordering)

### Rules:

- One task per subagent for focused execution
- Clear, specific instructions with expected output format
- Set scope boundaries -- subagents must not modify files without explicit instruction

## Build & Lint Commands

- **Local lint (engine and AI)**: `make rust-clippy-local CLIPPY_PACKAGES="reversi-engine reversi-ai"`
- **Local lint (GDExtension, all targets)**: `make rust-clippy-local CLIPPY_PACKAGES=reversi-godot CLIPPY_ALL_TARGETS=1`
- **CI lint**: `cargo clippy --workspace --all-targets -- -D warnings`
- **Test (engine)**: `cargo test -p reversi-engine`
- **Test (AI)**: `cargo test -p reversi-ai`
- **Build (GDExtension)**: `cargo build -p reversi-godot`

See [Rust quality gates](docs/specs/rust-quality-gates.md) for crate selection,
targets, features, and handoff requirements.

## Tech Stack

- **Game engine**: Godot 4.5 (GDScript)
- **Core engine**: Rust (reversi-engine crate, pure logic)
- **AI engine**: Rust (reversi-ai crate, Negascout search + pluggable evaluators)
- **GDExtension bridge**: Rust (reversi-godot crate, gdext v0.4.5)
- **Cargo workspace**: root Cargo.toml with members `rust/reversi-engine`, `rust/reversi-ai`, and `rust/reversi-godot`
