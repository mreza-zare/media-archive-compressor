# Documentation Index

Audience: users, contributors, and coding agents. Use this index to choose the sources relevant to a task. All sources below are **current**; no planned roadmaps or archived design documents are stored in this repository. Keep this index complete whenever documents are added, renamed, removed, or change status.

| Document | Covers | Audience / When to read | Status |
| --- | --- | --- | --- |
| [README](../README.md) | Overview, profiles, 6-gate safety summary, prerequisites, configuration, GUI/MCP usage, MCP client snippet, test command, and Persian summary | Users and operators running or configuring the app | Current |
| [product.md](product.md) | Purpose, users, problem, scope, implemented capabilities, workflows, visible rules, boundaries, and limitations | Users and contributors evaluating or changing behavior | Current |
| [architecture.md](architecture.md) | Module layout, responsibilities, runtime configuration, data flow, persistence (`state.json`, `run.lock`, `progress_report.csv`), 6-gate pipeline, concurrency, and failure behavior | Contributors and coding agents before changing code | Current |
| [planner-agent-guide.md](planner-agent-guide.md) | AI-agent Phase 1 planning playbook: script vs. agent roles, 5-step workflow, rubric & hard overrides, batch review JSON schema, subagent prompt template, and validation checklist | AI agents and operators reviewing videos before Phase 2/3 compression | Current |
| [MIT License](../LICENSE) | Reuse and distribution terms | Anyone copying or distributing this repository | Current |

Notes:
- **No `docs/database.md`:** this repository neither owns nor manages a database, schema, or migrations (it persists state in local JSON/CSV files; see [architecture.md](architecture.md#persistence-and-state)).
- **No `AGENTS.md` yet:** root agent instructions are not currently present; if added later, link it from this index.
- **No separate module docs:** the codebase consists of six small Python modules (`config.py`, `engine.py`, `audio_engine.py`, `planner.py`, `main_gui.py`, `mcp_server.py`); technical detail lives directly in [architecture.md](architecture.md) and the source files.
- **Runtime and private data:** `config.local.json`, `data/`, `video_plan.*`, `state.json`, `audio_state.json`, `progress_report.csv`, `audio_report.csv`, `run.lock`, `thumbs/`, `clips/`, `staging/`, `_backup_originals/`, and all media files are gitignored and excluded from this repository.
