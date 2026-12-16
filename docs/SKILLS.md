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
- **Local persistence:** SQLite (`skills.database_path`) with schema
  versioning; duplicate names (case-insensitive) are refused; a newer schema
  is refused without touching the file; a corrupt database is kept as-is.
- **Execution:** `SkillsService.run` compiles a READY plan (goal
  `skill: <name>`, metadata holds only ids/names/parameter names — never
  values) and calls `TaskService.run` with a `skilltask_...` id. The task
  executor calls `ToolService.execute` for every step. `--approve` installs
  the normal task-scoped approval provider for that run only; `critical`
  tools remain denied. Scheduler runs never carry approval: `ASK` tools fail
  closed immediately.
- **Audit events:** `SkillCreated`, `SkillRemoved`, `SkillRunStarted`,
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
```

- `get` / `remove` / `run` accept the skill id or exact name
  (case-insensitive).
- `--params` takes typed JSON; `--param` coerces a value using the declared
  parameter type (`integer`, `number`, `boolean`, otherwise `string`).
- `skills run` exits `0` only when the task reaches `completed`; `ASK`-level
  steps without `--approve` fail closed and exit `1`.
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
