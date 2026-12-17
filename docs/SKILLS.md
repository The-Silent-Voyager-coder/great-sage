# Skills (Compiled Procedures)

> Status: implemented (`greatsage/skills/`). A skill is a named procedure
> saved locally: typed parameters, ordered tool steps, and a maximum tool
> risk. Skills contain **no execution authority** — compiling renders a Plan
> and running goes through `TaskService` → `ToolService.execute` (the same
> security pipeline as any other tool call).

## 1. Contract

- **Definition:** `name`, `description`, `parameters`, `steps`, `max_risk`
  (`safe` | `low` | `medium` | `high`; `critical` is refused), optional
  `metadata`. Unknown fields are rejected.
- **Parameters:** typed (`string` / `integer` / `number` / `boolean`),
  unique lowercase names; `required` (default `true`), optional `default`,
  optional string `choices`, description. Unknown supplied keys, missing
  required values, and wrong types fail before any execution.
- **Steps:** 1..n contiguous `sequence`, a `description`, a registered
  `tool_id`, JSON arguments, optional acceptance criteria/rollback hint.
  Argument templates reference parameters with `{{name}}`: an exact
  `"{{name}}"` keeps the typed value, embedded `"top {{name}}"` becomes
  text. Undeclared placeholders fail validation.
- **Risk cap:** every step's registered tool risk must be ≤ the skill's
  `max_risk`; `critical` tools are always refused. Runtime shell/path
  classification still runs unchanged in `SecurityPolicy`.
- **Local persistence:** SQLite (`skills.database_path`, schema v2) with
  schema versioning; duplicate names (case-insensitive) are refused; a newer
  schema is refused without touching the file; a corrupt database is kept
  as-is. Every write stores an immutable definition snapshot in
  `skill_versions` and evaluation evidence in `skill_evaluations`.
- **Execution:** `SkillsService.run` compiles a READY plan (goal
  `skill: <name>`, metadata holds only ids/names/parameter names — never
  values) and calls `TaskService.run` with a `skilltask_...` id. The task
  executor calls `ToolService.execute` for every step. `--approve` installs
  the normal task-scoped approval provider for that run only; `critical`
  tools remain denied. Scheduler runs never carry approval: `ASK` tools fail
  closed immediately.
- **Audit events:** `SkillCreated`, `SkillRemoved`, `SkillUpdated`,
  `SkillRolledBack`, `SkillEvaluated`, `SkillRunStarted`,
  `SkillRunCompleted`, `SkillRunFailed` carry ids, counts, state, duration,
  and redacted errors only — never parameter values, prompts, or arguments.

## 2. Definition example

```yaml
name: "Workspace README"
description: "List a workspace and read its README."
max_risk: "low"
parameters:
  - name: "root"
    type: "string"
    required: true
    description: "Absolute workspace path inside allowed roots"
steps:
  - sequence: 1
    description: "List the workspace"
    tool_id: "filesystem.list"
    arguments:
      path: "{{root}}"
      recursive: false
  - sequence: 2
    description: "Read the README"
    tool_id: "filesystem.read"
    arguments:
      path: "{{root}}/README.md"
```

## 3. CLI

```text
greatsage skills create --file PATH [--config PATH] [--json]
greatsage skills list|get|remove|health [--config PATH] [--json]
greatsage skills run SKILL_ID [--param KEY=VALUE ...] [--params JSON]
                 [--approve] [--config PATH] [--json]
greatsage skills propose [--out DIR] [--config PATH] [--json]
greatsage skills evaluate SKILL_ID [--param KEY=VALUE ...] [--params JSON]
                 [--approve] [--config PATH] [--json]
greatsage skills evaluations SKILL_ID [--limit N] [--config PATH] [--json]
greatsage skills versions SKILL_ID [--config PATH] [--json]
greatsage skills update SKILL_ID --file PATH [--note TEXT] [--config PATH] [--json]
greatsage skills rollback SKILL_ID --to N [--config PATH] [--json]
```

- `get` / `remove` / `run` / `evaluate` / `evaluations` / `versions` /
  `update` / `rollback` accept the skill id or exact name
  (case-insensitive).
- `--params` takes typed JSON; `--param` coerces a value using the declared
  parameter type (`integer`, `number`, `boolean`, otherwise `string`).
- `skills run` exits `0` only when the task reaches `completed`; `ASK`-level
  steps without `--approve` fail closed and exit `1`.
- `skills evaluate` exits `0` only when the evaluation `passed`; the
  `TaskReport` evidence is stored either way and printed as JSON with
  `--json`. `skills evaluations` lists stored evidence newest first.
- `skills propose --out DIR` writes one deterministic YAML draft per repeated
  tool sequence and never overwrites an existing file.
- `skills health` exits `1` when the subsystem is unavailable/disabled.

## 4. Configuration

```yaml
skills:
  enabled: true
  max_steps: 12        # ceiling 25
  max_skills: 200      # ceiling 500
  database_path: "C:/GREATSAGE/data/sage-skills.db"
```

## 5. Standing-watch schedules

Scheduler kinds `skill` and `agent` use skills and the bounded agent loop:

```yaml
kind: skill
payload:
  skill_id: "skill_..."
  params: {root: "C:/GREATSAGE/workspaces"}
  allowed_tools: ["filesystem.list", "filesystem.read"]
  quiet_hours: {start: "22:00", end: "07:00"}
```

```yaml
kind: agent
payload:
  prompt: "Check system health and summarize anything unusual."
  allowed_tools: ["system.info"]
  max_steps: 4
```

- `allowed_tools` restricts the run's tools inside `SecurityPolicy`
  (`ToolRequest.allowed_tools`); it only tightens and never widens policy.
  For skill schedules it is checked before running.
- Schedules reject `approved` / `approval` payload keys. Agent watch jobs
  run with an immediately-denying approval provider; skill/tool jobs run
  without one. `ASK` tools fail closed, `critical` remains denied.
- `quiet_hours` (local time from `core.timezone`, supports windows crossing
  midnight) skip due runs untouched; they stay due and run after the window.
- `last_run_at` / `last_status` / `last_summary` persist per schedule;
  skill runs persist in the task DB and agent runs in run history
  (metadata only). Summaries carry ids/state/counts, never prompts/params.

## 6. Trace-to-skill promotion (proposer, evaluator, versioned restore)

A2 turns repeated successful agent workflows into operator-reviewed skills
without adding a privileged runtime or a new dependency.

- **Proposer (`skills propose`):** reads the existing advisory `save_skill`
  hints from agent-run history (`traces suggest`; metadata-only ordered
  `tool_ids` and run counts, at least 2 completed runs sharing a 2–12 step
  sequence). It renders one deterministic draft per sequence:
  `skill_<sha256 prefix>` id, `metadata.draft = true`,
  `metadata.source = "agent_run_traces"`, `metadata.supporting_runs`, and one
  typed parameter per required scalar tool argument (`s<step>_<arg>`) mapped
  by `{{placeholder}}`; the skill's `max_risk` is the highest step tool risk.
  History stores no arguments, so parameter values are intentionally left for
  the operator at evaluation; tools whose required arguments are arrays/
  objects (not representable by typed skill parameters) and unknown/critical
  tools are skipped with an explicit reason. Read-only: nothing is saved and
  no tool runs. `--out DIR` writes `skill_<id>.yaml` files with exclusive
  create (`x`) so existing drafts are never overwritten.
- **Evaluator (`skills evaluate`):** compiles the skill to a READY plan and
  runs it once through `TaskService.run` → `ToolService.execute` (the normal
  policy/approval/audit pipeline; `--approve` installs the task-scoped
  provider for that single evaluation only, and `critical` tools stay
  denied). The stored evidence record contains the skill version, task/plan
  ids, terminal state, step counts, total duration, and per-step sequence,
  tool id, success, duration, and secret-redacted error — never parameter
  values, rendered arguments, tool outputs, or artifacts. Deterministic
  criteria are scored from `TaskReport` step success; free-text
  acceptance criteria are listed under `display_only_criteria` and never
  auto-passed. Evidence is stored in `skill_evaluations` and summarized by
  `SkillEvaluated` (ids/counts/state/duration only).
- **Versioned restore (`skills update` / `skills rollback`):** every create
  records version 1; `skills update` replaces the definition (same id and
  `created_at`, preserving tool-risk and step-limit validation) as a new
  version; `skills rollback ID --to N` restores the stored snapshot from
  version N as a new version (not a rewrite) and rejects unknown targets.
  `skills versions ID` lists version metadata (`version`, `created_at`,
  `note`; notes are secret-redacted and bounded). Rollback restores the
  definition only; side effects already performed by earlier runs are not
  reversed. Removing a skill deletes its versions and evaluation rows.
- **Migration:** schema v1 databases migrate in place to v2; existing skills
  receive a `version 1` snapshot noted `migrated`. Newer schemas are still
  refused untouched and corrupt files are still kept as-is.
