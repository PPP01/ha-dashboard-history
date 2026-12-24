# Development & Testing Guide

This guide covers architecture conventions, running the test suite, working with the disposable Docker testbed, and guidelines for contributing to **Dashboard History**.

---

## 1. Architecture & Module Separation

The codebase strictly separates core business logic from Home Assistant runtime hooks:

```mermaid
flowchart TD
    subgraph HA_Layer ["Home Assistant Integration Layer (Async)"]
        Init["__init__.py (Lifecycle)"]
        Capture["capture.py (Lovelace Event Hooks)"]
        Services["services.py (18 Admin Actions)"]
        WS["websocket_api.py (Panel RPC API)"]
        Panel["panel.py (Static Assets & HTML Serving)"]
        Monitor["monitor.py (Dashboard Check & Repair Issue)"]
    end

    subgraph Core_Layer ["Core Logic (Pure Python, Zero HA Imports)"]
        Analyze["analyze/ (card matching, explanation, undo planning)"]
        Restore["restore.py (Surgical Undo & Replacement Planner)"]
        Store["store.py (Dulwich Git Commit & Tree Management)"]
        Report["report.py (Diagnostics Report Builder)"]
        Versions["versions.py (Milestone Tags & Automatic Versioning Rules)"]
        Keys["keys.py (Dashboard Key Normalization & Slugs)"]
        YamlIO["yaml_io.py (YAML Round-Trip & Formatting)"]
        Checkup["checkup.py (Dashboard Check Rules & Path Fixes)"]
    end

    HA_Layer -->|Calls via Executor| Core_Layer
```

### Pure Python Modules (No HA Imports)
The following eight modules contain zero `import homeassistant` statements:
- `analyze/`: Package (`model`, `matching`, `removed`, `explain`, `undo`) for card diffs, moves, additions, deletions, explanations, and undo planning.
- `restore.py`: Generates surgical undo patches, conflict detection, and replacement previews.
- `store.py`: Dulwich-based repository storage, commit creation, and tree management.
- `versions.py`: Named milestone tags and the rules behind the automatic ones (initial baseline, daily marks).
- `report.py`: The anonymized `data` block of the diagnostics download — counts and sizes only.
- `keys.py`: Canonical dashboard key normalization (`lovelace.xxx` vs `_default` vs slug).
- `yaml_io.py`: Deterministic YAML parsing and serialisation.
- `checkup.py`: The dashboard check — which views lack a URL path of their own, suggested paths, applying a fix to a copy, and when the repair issue is news.

Because they are free of Home Assistant dependencies, they can be tested instantly in standard Python environments.

---

## 2. Hard Invariants & Design Rules

These rules are non-negotiable across the entire codebase:

1. **No shelling out to `git`:** All Git interactions must use [Dulwich](https://www.dulwich.io/). HA OS, Container, and Core environments cannot guarantee that a `git` binary exists.
2. **No monkey-patching:** Never intercept or patch Home Assistant internal classes, methods, or WebSocket endpoints.
3. **Never block HA startup:** Any exception encountered during startup or save recording is caught and logged. A degraded dashboard history is tolerable; a hanging Home Assistant instance is not.
4. **Executor for disk & git operations:** Dulwich calls perform synchronous disk I/O. All repository writes and reads must run inside `hass.async_add_executor_job`.
5. **Admin privileges required:** Every WebSocket command (`@websocket_api.require_admin`) and service action (`async_register_admin_service`) requires administrator privileges.
6. **No state mutation without preview:** Any irreversible action (restoring state, rewriting history, dropping tags) requires an explicit `confirm: true` payload. Without it, the backend returns only a preview diff.

---

## 3. Running Unit Tests

Unit tests are executed via `pytest`:

```bash
# Once, best in a virtualenv outside the repository
python3 -m pip install pytest pyyaml "dulwich==1.2.14"

# Run the entire test suite
python3 -m pytest tests/ -v
```

### Complexity and Import Guards

Two guards run in CI next to pytest, and locally with the pinned versions (`python3 -m pip install "ruff==0.16.9" "import-linter==2.15"`, best in a virtualenv outside the repository):

```bash
python3 tools/complexity_ratchet.py   # complexity may only go down
lint-imports                          # Home Assistant stays out of the core; analyze is layered
```

The ratchet compares ruff's complexity measurements with `tools/complexity-baseline.json`. A function new to the list, or a known one that grew, fails it; so does one that shrank without the baseline being lowered. `# noqa` does not help — the exception belongs in the baseline, where a reviewer sees it.

### Real Storage Integration Tests
Some tests verify behavior against real-world, complex dashboard datasets (1,000+ cards and deeply nested stacks):
- Set the environment variable `DASHBOARD_HISTORY_REAL_STORAGE=/path/to/.storage`, or
- Create an untracked file `tests/.real-storage` containing the path to a test `.storage` directory.

If neither is configured, these real-storage tests **skip visibly** (`...s...`) rather than silently passing.

---

## 4. Integration Testing with Disposable Docker

While unit tests cover the pure Python core, integration with Home Assistant's event bus, WebSocket protocol, and panel loading requires a live runtime. A throwaway Docker Compose setup is provided under `docker/`:

```bash
# Start the disposable Home Assistant container
docker compose -f docker/compose.yaml up -d

# Once: what the checks need on your side
python3 -m pip install requests websockets

# Run end-to-end WebSocket and service verification
python3 tests/integration/run_checks.py

# Run browser automation tests against the frontend panel
python3 tests/integration/look_at_panel.py
```

### Where Data Lives During Docker Tests
- **Container compose file:** `docker/compose.yaml` (version-controlled).
- **Test instance configuration & bearer tokens:** Kept in `../ha-dashboard-history-test/` **outside** this repository to prevent credential leaks.
- **Integration code:** The working tree `custom_components/dashboard_history` is bind-mounted directly into the container. Code changes take effect immediately upon container restart (`docker restart dashboard-history-test`).

### Container-Internal Tests
To test operations that require Home Assistant imports without spinning up the full event loop (e.g. calendar boundaries, unloading in the middle of a recording, or a save that arrives while a path fix is being written):

```bash
docker exec -i dashboard-history-test python3 - < tests/integration/run_day_marks.py
docker exec -i dashboard-history-test python3 - < tests/integration/run_unload.py
docker exec -i dashboard-history-test python3 - < tests/integration/run_save_guard.py
```

---

## 5. Capturing Demo & Documentation Screenshots

High-resolution retina screenshots for the documentation are generated automatically with headless Chrome (`google-chrome` has to be on the PATH):

```bash
# Start the demo container on port 8125
docker compose -f docker/compose.demo.yaml up -d

# Capture both Light and Dark mode screenshots
python3 tools/capture_demo_screenshots.py
```

The script populates `docs/images/` with optimized 2x retina captures.

---

## 6. Language Conventions

- **English for all public artifacts:** Code, comments, docstrings, commit messages, documentation, GitHub issues, and PRs are strictly in English.
- **German design journal:** The design records under `docs/superpowers/` are the author's internal development journal documenting historical architectural decisions and empirical measurements.
