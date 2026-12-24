# Changelog

## Unreleased

### Added

- Lightweight native Markdown rendering for task output, including headings, emphasis, lists, task lists, quotes, tables, fenced and inline code, and safe clickable HTTP(S)/email links.
- A real task-manager screenshot showing Claude Code orchestrating two Grok 4.5 workers.
- `second-opinion image-tools` for machine-readable discovery of native image-generation capabilities exposed by installed coding harnesses.
- `second-opinion image` for reference-aware, foreground or managed-background image creation through a selected harness's existing native tool.
- Strict raster artifact verification and an explicit design-concept-to-implementation-worker handoff workflow.

### Changed

- The internal CLI version advances from 1.6.1 to 1.7.0 so existing installations detect the native image-generation workflow.
- The internal CLI version advances from 1.7.0 to 1.7.1 so existing installations detect the fixes below.
- `second-opinion wait JOB_ID` exits 1 when the job failed, crashed, or was stopped. It used to exit 0, so scripts that relied on that need to check the result.

### Fixed

- Windows status checks no longer signal or stop detached workers; they read the process state through a read-only handle (#22).
- On Windows, `jobs` and `wait` no longer fail when they read a job at the moment its worker saves it.
- A job whose worker process died mid-turn is reported as `crashed` instead of `finished` in `jobs`, JSON output, both task managers, `wait`, and team results. It can be retried like a failed job.
- Stopping a job signals only the worker process it launched, never an unrelated process that was later given the same process ID. The same check keeps a reused ID from showing an old job as running.
- Two managers that launch a worker for the same queued turn no longer take the job over from each other.
- `second-opinion image --reference` no longer loses the prompt with Codex and Claude Code. Their attachment flags took the prompt as another file, so the task failed before it began.
- Agents can read the header of the installed skill files again. It was indented, so its name and description were ignored. Run `second-opinion install` to rewrite them. The unused `allowed-tools` line is gone: your own permission rules decide which commands run, as before.
- Task text, answers and logs in `~/.second-opinion` are closed to other accounts on the computer.
- Grok Build consult runs now use Grok's `read-only` sandbox. Until now only the prompt asked Grok not to edit files.
- Consult tasks for Google Antigravity are refused, and `auto` skips it for them: its CLI has no read-only option, so it could edit files. Teams with reviewers need another agent or `--mode work`.
- The documentation says how each agent enforces consult mode.

## GitHub Release 1.0.1 — 2026-08-03

Second Opinion now orchestrates parallel implementation and review teams, with live benchmark evidence for choosing the right model and harness.

### Added

- `second-opinion team` for 1–32 genuinely parallel native-harness workers with `build`, `review`, `balanced`, and custom role strategies.
- Team ids, worker roles and indices, `jobs --team TEAM_ID`, whole-team `wait`, and team-aware native/terminal manager listings.
- Provider-native `--reasoning`/`--effort` support for Codex, Claude Code, OpenCode, Grok Build, and Antigravity, including next-turn effort steering.
- `second-opinion benchmarks` for keyless Artificial Analysis model Intelligence, Coding, and Agentic indices, cost/time per task, pricing, and speed.
- Harness-specific Artificial Analysis Coding Agent Index results with coding-task cost, time, steps, and tokens.
- Six-hour benchmark caching, stale-cache fallback, offline reads, filtering, sorting, and machine-readable JSON for orchestrator models.

### Changed

- Generated skills and documentation now teach implementation worker pools and reciprocal orchestration, not only review-oriented delegation.
- The task manager displays team roles and worker positions and can change both model and reasoning effort for future turns.
- The internal CLI version advances from 1.5.0 to 1.6.0 so existing installations detect this update. `1.0.1` is the GitHub release version for this milestone.

### Privacy and performance

- Benchmark access requires no Artificial Analysis API key, account, sign-in, browser runtime, or third-party Python package.
- Benchmark requests contain no repository data, prompts, or task records and retain visible Artificial Analysis attribution.
- Teams remain opt-in local child processes; normal CLI use and coding-agent applications are unchanged.

## GitHub Release 1.0 — 2026-08-03

Second Opinion's first GitHub release adds a cross-platform manager for delegated coding-agent work.

### Added

- Lightweight native task-manager window for macOS, Windows, and Linux, opened by default for background tasks.
- Terminal manager with the same core task controls.
- `--manager app|terminal|none`, `--ui`, `--no-window`, and `SECOND_OPINION_MANAGER` preferences.
- Live task output, queued steering messages, next-turn model changes, stop, retry, archive, restore, and task creation.
- Managed turn workers that keep each task on its specialized Codex, Claude Code, OpenCode, Grok Build, or Antigravity CLI harness.
- Cross-platform GitHub Actions CI on Python 3.10 and 3.13.

### Isolation and performance

- No browser, Electron runtime, local server, or always-on daemon.
- Normal foreground CLI commands do not load the GUI toolkit or start a manager.
- The manager only reads and writes Second Opinion job records and does not edit coding-agent applications or settings.
- Displayed log data is capped to keep long-running task views responsive.

The internal CLI version advances from 1.4.0 to 1.5.0 so existing installations can detect this update. `1.0` is the GitHub release version requested for this milestone.
