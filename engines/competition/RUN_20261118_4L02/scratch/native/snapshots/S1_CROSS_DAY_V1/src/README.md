# Source code map

## Authoritative product code

New product work belongs in [`loadagent/`](loadagent/). The real UI chain is:

```text
app.py
  -> loadagent/presentation/operator_console.py
  -> loadagent/presentation/unified_workbench.py
  -> application/realtime/calendar_* -> InteractiveSession(S1, block_space)
  -> domain, infrastructure, integrations and exports
```

| Directory | Responsibility |
|---|---|
| `loadagent/application/` | Workflow orchestration and application services |
| `loadagent/domain/` | Deterministic loading, fleet, validation and rule logic |
| `loadagent/exports/` | Delivery documents and visualization exports |
| `loadagent/infrastructure/` | Audit, persistence and runtime infrastructure |
| `loadagent/integrations/` | LLM and isolated research integration boundaries |
| `loadagent/presentation/` | Streamlit UI and static viewer assets |
| `loadagent/legacy/` | Historical implementations; new product code must not depend on them |

## Compatibility modules

The Python files directly under `src/` preserve existing imports such as
`from src.operator_application import ...`. Most forward to the authoritative
module through `src.loadagent._compat`; they are compatibility entry points,
not a second implementation directory.

Before removing a compatibility module, prove that no application, script,
test or documented `python -m` entry still imports it. Do not add new business
logic to these wrappers.

## Minimum verification

```powershell
python -m compileall -q src/loadagent
python -m pytest -q
```
