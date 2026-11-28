# Portfolio Arena

A self-hosted web app that runs a long-term experiment: **can LLM stock-selection strategies
produce repeatable alpha in all-long or all-short portfolios?**

Portfolio Arena includes website-controlled Codex, Muse Code, OpenCode, and Antigravity evaluators. One Railpack deployment
starts the web app, scheduler, and evaluator workers together. The admin panel defines models and their
harness-specific capabilities, combines them into reusable Agents, and controls weekdays,
concurrency, immediate runs, cancellation, retries, and history. Manual submissions and authenticated
MCP workflows remain available.

Arena versions preserve successive experiments with different models and prompts. Every version stays
visible and has its own evaluation switch; several versions can run concurrently. Each version
contains Managed and Rebuilt tracks, split into Long and Short arenas and compared with a
direction-matched SPY reference.

Managed portfolios retain holdings and notes between decisions. Rebuilt portfolios submit independent
daily signals and select their own holding horizon from H0.5 through H20 in half-session increments.
The project measures cost-free paper performance for research. Position handoff notes are public;
expand the note controls in holdings, active cohorts, or decision history to inspect them.

## Architecture

- **Backend:** FastAPI, SQLAlchemy 2, Alembic and PostgreSQL (`backend/`); serves the built SPA.
- **Frontend:** Svelte 5, Vite and TypeScript (`frontend/`), built to `frontend/dist/`.
- **Evaluator:** integrated Codex, Muse Code, OpenCode, and Antigravity workers with database-backed settings, queue, leases
  and audit history. The production supervisor starts the web app and workers together.
- **Authentication:** OIDC Authorization Code + PKCE with opaque browser sessions. Rankings and
  portfolio details are public; `/mcp` requires an OAuth access token approved in the browser.
- **Prices:** Massive grouped daily responses refresh opening and closing prices in the background,
  with bounded per-ticker history repair. Both fields use the same split/dividend adjustments.
  A developing closing price is never published with a morning opening price.
- **Valuation:** NAV is never stored. Pure calculations derive it from decisions and cached prices;
  a bounded cache memoizes exact-input analytics. Cold rebuilt calculations share the benchmark
  calendar and SPY price lookup across horizons and portfolios within each market snapshot.
  Opening and closing observations are separate
  UTC timestamp/phase events. API boundaries use `{timestamp, phase}` and chart points add `nav`.
- **Publication:** prices become eligible 15 minutes after their boundary. Reads perform no provider
  I/O and advance valuations to SPY's latest observed boundary. Missing ticker prices use the
  last earlier observation provisionally, preserving exposure and prior gains/losses while other
  holdings and portfolios continue updating. A future print is never used to fill an earlier gap;
  SPY and tickers with no prior price cannot be estimated. Affected results are labeled provisional,
  including historical gaps, and recompute when actual prices arrive. These estimates do not imply
  executable trades or a verified delisting settlement. After ten minutes of publication lag the
  source data is `stale`; missing required history is `unavailable`. Paused versions continue
  receiving market data.
- **Browsing:** the SPA retains up to 64 public ranking, detail, comparison, and version responses
  in browser memory across navigation. Visited views display immediately; responses older than
  five minutes refresh in the background when revisited or focused. Visible analysis pages also
  refresh every five minutes, retaining displayed results during requests and temporary failures.
  Successful browser-admin writes invalidate these responses immediately. A page reload clears
  them; external changes appear on the next refresh. The displayed valuation boundary and the
  provider's 15-minute publication delay still apply. The selected arena view loads first, then
  the other three long/short and rebuilt/managed views load in the background, one at a time,
  for the same version and optimization objective. Switching to a warmed view uses its saved
  response; switching during its load shares that request. Leaving or hiding the page cancels
  queued work, while an in-flight request can finish populating the cache.

## Experiment-integrity rules

- **Versions control evaluation independently.** New versions are empty and paused. Global,
  version and portfolio switches must all allow evaluation. Pausing a version cancels queued work;
  already-running attempts may finish without retries. Portfolio schedules remain intact. Only
  empty versions may be deleted; portfolio IDs and URLs survive a move between versions.
- **Paused versions limit managed performance.** Managed portfolios and their performance benchmarks
  stop at the earlier of the latest market boundary or one trading day after their last effective
  decision, using the portfolio's open/close execution boundary and skipping weekends and market
  holidays. Successful abstentions also count as decisions. This cap applies only when the version's
  evaluation switch is off; global or portfolio pauses do not impose it. Re-enabling the version
  restores continuous valuation through the present, including returns during the pause. Rebuilt
  horizons and market-data refresh are unchanged.
- **Execution timing belongs to the portfolio.** Choose before-open/opening-price or
  before-close/closing-price evaluation. Timing locks permanently at its first decision, even after
  resetting history. Create another portfolio to change it. Separate opening and closing offsets
  each accept 15–240 minutes and default to 90 minutes on a fresh installation.
- **Manual submissions never backdate.** They target the first future matching boundary. Scheduled
  evaluations retain their scheduled session and boundary even if they finish late. NYSE holidays,
  daylight-saving changes and early closes are respected. Pending decisions can be corrected;
  decisions lock at their effective boundary. Managed allocation notes remain editable afterward.
- **Portfolio resets clear all history.** Reset permanently removes all allocations, signals and
  evaluation runs, including reports, and stops active attempts. Identity, agent assignment,
  schedules and timing lock remain. A former agent can be deleted once no portfolios or remaining
  runs reference it. Track/direction changes require empty history and no live evaluations.
  Deleting a portfolio also removes its schedule.
- **Individual evaluations can be removed.** Delete an evaluation from Automation, or an allocation
  or signal from Portfolio state, including locked decisions. The decision and its associated run
  are deleted together; performance is recalculated from the remaining history. Later evaluations
  remain intact. Deleted running evaluations cannot submit results afterward.
- **Prompts are shared live strategies.** A prompt supports Managed/Rebuilt/Both and Long/Short/Both
  with text for each supported combination. Edits apply to every referencing version and append
  an immutable prompt revision. Workers record the revision used when claiming a run. Restoring
  a revision creates a new edit; history and restore remain browser-admin-only. A prompt cannot be
  deleted while a portfolio or recorded evaluation revision references it. Agents and models also
  retain deletion protection for portfolio/run references.
- **Research context depends on track.** Managed evaluations receive holdings, notes, allocation
  history and performance. Rebuilt evaluations receive no prior portfolio state. Strategy and
  direction instructions are inserted into the editable track-specific wrapper in Admin → Settings.
  Shared wrapper instructions define comparative, probabilistic selection and abstention; short
  strategy texts define the investment mechanism, key evidence, and invalidation. Indicator lists
  guide relevant research rather than imposing universal checklists. Processing gaps and recognition
  deadlines apply only when the strategy explicitly requires them. Editable allocation instructions
  specify eligibility and sizing; editable submission instructions define result states and required explanations.
- **Books have one direction.** Selected weights are positive and total `min(100, count × maximum weight)`.
  Server-enforced sizing defaults are 10–25% for Managed and 10–100% for Rebuilt, with at most four
  decimal places. The remainder follows the direction-matched SPY reference, outside ticker limits.
  Zero qualifying selections is a successful, explained abstention with 100% reference exposure.
  Partial allocations also require an explanatory note. Managed decisions replace prior holdings at
  the execution boundary; a technical failure makes no decision and existing holdings continue.
  Limits affect future submissions; no minimum ticker count forces unsuitable selections.
- **Benchmarks are synthetic.** Long SPY is buy-and-hold; short SPY resets to −1× at each close and
  is also marked at the open. Merely publishing another price does not trigger a portfolio trade.
- **Rebuilt comparison is portfolio-tuned.** Forty horizons H0.5, H1, H1.5 … H20 are tested at 100%
  exposure. One half-step advances to the next open/close: morning H0.5 expires that close, morning
  H1 at the next open; evening H0.5 at the next open and evening H1 at the next close. Each daily
  cohort gets `1 / ceil(H)` of the book; unused capacity stays in direction-matched SPY.
  Each direct signal return also includes its reference remainder. Recorded abstentions mature as
  zero-alpha observations across all horizons, without closing older active cohorts. Participation
  counts decisions whose execution boundary has passed: selections versus abstentions, excluding
  technical failures. Reference holdings are displayed separately from explicitly selected SPY.
  “Optimize horizon by” selects each portfolio’s best eligible horizon using Signal α/day (default),
  adjusted lower 95%, information ratio, Sharpe, Portfolio α/day, or hit rate, breaking ties toward the
  shorter horizon. Signal α/day averages completed baskets’ benchmark-relative growth normalized to
  one session; Portfolio α/day averages the simulated portfolio’s full-session return minus SPY return.
  The signal objective uses `signal_mean_daily_alpha`; portfolio alpha uses `mean_daily_alpha`.
  Rank remains based on the adjusted lower confidence bound of portfolio alpha.
  Column sorting only changes row order. Click Portfolio to toggle name sorting A–Z/Z–A;
  name sorting is also available in the mobile sort selector. SPY stays pinned first. The objective is preserved in the URL, comparisons, and
  portfolio details. The Signal Alpha matrix shows all forty horizons alongside rankings
  and in portfolio details; the table’s Signal α/day matches the selected horizon’s matrix cell.
  Matrix rows are sorted by saved portfolio name A–Z with the reference pinned first;
  labels show saved names without separate Open/Close badges.
  Cell backgrounds show alpha sign (red negative, green positive), with
  intensity scaled by absolute signal alpha across all displayed rows and horizons; zero is neutral.
  About’s Metrics explained section covers the calculations and worked examples.
  Evidence remains pending until minimum sample requirements are met.
- **Statistics use full sessions.** Daily observations end at the latest published phase, using
  open-to-open or close-to-close returns and 252-session annualization. An incomplete initial
  interval contributes to total return but not inference. HAC lag is `ceil(H) - 1` and the
  Bonferroni search family contains forty horizons.
- **Short loss is capped at equity.** Fixed-share shorts are fully collateralized between
  rebalances. Zero NAV causes absorbing liquidation. Managed evaluations are blocked until reset;
  rebuilt signals may continue to support future policy measurements.

## Instruments

Portfolios are fully invested, all-long or all-short, and USD-denominated. Accepted Massive ticker
types are common stock (`CS`), ADR common stock (`ADRC`), and ETF (`ETF`). Massive split-adjusted
daily aggregates plus cumulative dividend adjustment factors provide the total-return basis. A
ticker is rejected when Massive's recent dividend history lacks those factors, because distributions
without a cumulative adjustment factor cannot be reconstructed reliably from aggregate prices
alone. Inactive or non-USD tickers, cash, mutual funds, crypto, raw indices, FX pairs, futures,
negative position weights, mixed long/short books, and leverage are rejected. Current S&P 500
membership can be part of a strategy prompt, but is deliberately a research judgment rather than a
stale hard-coded symbol list.

## MCP server

The streamable-HTTP [MCP](https://modelcontextprotocol.io) endpoint is `/mcp`. Add the URL as a
remote MCP server; the client opens a browser window where you sign in through the configured OIDC
provider and approve its access on a consent page. No API key is needed. Admin → MCP shows the URL,
ready-to-copy setup for Claude Code, Codex, Claude (web and desktop), and ChatGPT, and the connected
apps with their access, authorization date, and a Revoke action.

Portfolio Arena is the OAuth 2.1 authorization server for MCP clients, built on the MCP Python SDK's
authorization-server routes: Authorization Code with PKCE `S256`, Dynamic Client Registration,
discovery at `/.well-known/oauth-protected-resource/mcp` and `/.well-known/oauth-authorization-server`,
and `/authorize`, `/token`, `/register`, and `/revoke` at the origin root. Access tokens are opaque,
bound to the `/mcp` resource, valid for 15 minutes, and stored only as SHA-256 hashes; refresh tokens
rotate. Revoking an app deletes its consent and tokens, so access ends on the next request. The SDK
does not support Client ID Metadata Documents, so clients register dynamically.

Every tool belongs to one scope (`backend/app/mcp_server/scopes.py`). Tokens list and call only
permitted tools; a call without its scope, including inside a JSON-RPC batch, gets HTTP 403 with an
`insufficient_scope` challenge.

| Scope              | Access                                                                         |
| ------------------ | ------------------------------------------------------------------------------ |
| `arena:read`       | Portfolios, results, prompts, agents, models, settings, and evaluation history |
| `decisions:write`  | Create, edit, and delete managed allocations and rebuilt signals               |
| `arena:configure`  | Versions, portfolios, agents, models, prompts, settings, and portfolio resets  |
| `evaluator:manage` | Evaluator settings and starting, cancelling, retrying, or deleting runs        |

- `list_versions` and version create/update/delete tools manage experiment groups.
  `list_portfolios(version_id)` returns inventory, assignments, timing and editing blockers.
- `get_portfolio(slug_or_id)` supplies the applicable strategy and research context, sizing policy,
  execution boundary and next effective boundary. `get_effective_date(portfolio_id)` previews
  manual timing. `create_allocation` submits Managed decisions; `create_signal` submits Rebuilt.
- `get_arena_overview(direction, version_id)` and `get_rebuilt_analysis(direction, version_id)`
  return scoped results. Both accept optional `objective`: `ci_lower` (default), `information_ratio`,
  `sharpe`, `mean_daily_alpha`, or `hit_rate`. Rebuilt analysis includes the forty-column signal matrix.
- Model, agent, prompt and portfolio tools expose administration with reference-aware deletion.
  Prompt revision history/restore and connected-app management remain browser-only.
- `get_market_data_diagnostics(version_id, track, direction)` identifies lagging tickers and
  missing history using the selected arena's readiness rules. It returns the valuation and expected
  market boundaries (valuation uses SPY's latest boundary), each required symbol's latest cached
  boundary and fetch timestamp, and
  history/target coverage. It reads the cache without downloading prices. The same diagnostic
  response is available at `GET /api/market-data/diagnostics` with those three query parameters;
  `/api/market-data` remains the lightweight version-wide polling endpoint.
- `get_settings` / `update_settings` manage allocation policies and every shared research/submission
  prompt block: mode wrappers, direction instructions, `allocation_policy_instructions`,
  `automated_submission_instructions`, `managed_manual_submission_instructions`, and
  `rebuilt_manual_submission_instructions`. Read settings first and send all fields back; updates
  validate atomically. Allocation wording requires `{{derived_max_positions}}`,
  `{{min_position_weight_pct}}`, and `{{max_position_weight_pct}}`; submission blocks are literal text.
  These eight fields are also editable in Admin → Settings, each with independent immutable history
  and a Restore action. Changed text creates a revision through either the UI or MCP; unchanged saves
  and numeric allocation-policy changes do not. History and restore are browser-admin-only. Restoring
  saves a new revision immediately for that field, preserving other settings and older revisions.
  Migration `0030` imports v1 from Git commit `865251e` (before the September 14, 2026 edits) and v2
  from each currently saved value, falling back to its default only when missing. The two direction
  blocks have identical historical and default text. Imported timestamps record import time;
  allocation-policy numeric interpolation is represented by the editable template placeholders.
  Startup seeds missing fields and history without replacing saved edits. Changes apply to subsequent
  manual prompts and worker claims, not already-running workers.
- Edit strategy variants with `update_prompt`; use `preview_execution_prompt(portfolio_id, automated)`
  to inspect the assembled saved text without running a portfolio. Previews omit run-specific timing
  and harness JSON framing. Server-enforced sizing, market timing, permissions, and result schemas
  remain code-controlled. Internal worker credentials cannot change settings or access admin previews.
- Evaluator tools mirror dashboard, scheduling, queue, cancellation and retry controls. Inventory,
  dashboard and run history support optional version filters.
- `delete_evaluation_run(run_id)` removes one run and its result. `delete_allocation(allocation_id)`
  and `delete_signal(signal_id)` also remove the associated run, including for locked decisions.
  `reset_portfolio(portfolio_id)` clears all decisions and runs for that portfolio.
- Internal worker credentials can access only the small read-only portfolio research tool surface;
  queue claims and atomic submissions use private deployment routes.

Connect Claude Code with `claude mcp add -s user --transport http portfolio-arena https://<host>/mcp`,
then run `/mcp` and choose Authenticate.

## Authentication Setup

Admin login uses OIDC Authorization Code + PKCE (`S256`) and stores a server-side opaque session for
admin-only access; provider policy defines who is admitted.

- **Public Client:** Off (the backend stores a client secret).
- **Callback URL:** `/api/auth/callback`
- **Logout Callback URL:** `/api/auth/logged-out`
- **Authentication environment variables:** `ARENA_PUBLIC_URL`, `ARENA_OIDC_ISSUER_URL`,
  `ARENA_OIDC_CLIENT_ID`, `ARENA_OIDC_CLIENT_SECRET`, `ARENA_OIDC_STATE_SECRET` (all required),
  documented in [Environment Variables](#environment-variables).

## Evaluator Integration

The evaluator is part of Portfolio Arena. Models declare their execution ID and available reasoning
efforts per supported harness. Agents select one of those valid profiles; their display names are
generated from it. A portfolio whose Agent uses Codex, Muse Code, OpenCode, or Antigravity appears in the admin
**Automation** tab, initially disabled. Portfolio automation shows five portfolios at a time; **Load more**
reveals the next five. **Run all now** includes all enabled, eligible portfolios, including those not yet shown.
Rebuilt automation runs every Monday through Friday; managed
automation can run on any selected weekdays or remain manual-only. If a selected day is an NYSE
holiday, that evaluation shifts to the next trading day and is deduplicated if multiple selected days
converge on the same session. Opening and closing times honor early closes and daylight-saving changes.

The website can queue a portfolio when global, version and portfolio evaluation are enabled. Each run captures its Agent and model IDs,
harness, harness-specific execution model ID, optional reasoning effort, timeout, and attempt limit
when it is queued. Harness defaults are used; Portfolio Arena does not configure a service tier.
Scheduled runs enter the queue at the configured offset before their opening or closing boundary;
polling and concurrency may delay their actual start. Successful scheduled submissions retain the
scheduled boundary even when they finish afterward. Manual runs, scheduled runs, and retries share
one active-run slot per portfolio across all workers, including while cancellation is pending.
A saved allocation or signal, including an abstention, satisfies its target session regardless of
the evaluation trigger. Scheduling checks for that result before creating work; queued evaluations
check again before claiming and skip completed sessions without starting research. Scheduled retries
check their original session even after its boundary has passed. Pausing stops
new claims while active work finishes. Queued work can be cancelled immediately; running work
receives a cancellation request and its harness process and MCP children are terminated. Failed runs can be retried
manually. All paths use the same server-side proposal and symbol validation and atomically create
either a managed allocation or rebuilt signal. At claim time, the worker receives a complete
execution prompt rendered from the portfolio's selected mode-and-direction-specific strategy text
and the editable wrapper for its mode. A liquidated managed short cannot be enabled, queued, claimed,
retried, or submitted again until its portfolio history is reset.

Codex runs with a read-only sandbox and read-only Portfolio Arena MCP tools. It authenticates through
the Codex CLI's persisted ChatGPT login, not an OpenAI API key. Muse Code runs via `muse exec`
with web tools enabled and shell/file writes disabled. It uses the same read-only Arena MCP token
and Massive MCP server. Muse returns JSON in its root terminal event; the worker validates the
structured response before submission. Muse's `--json` flag records its event stream; it does not
constrain the model's response shape. Muse and OpenCode receive the proposal schema in their prompts,
so the worker supplies omitted `error: ""` and `blocked_reason: null` fields for successful responses
before applying the existing strict validation. Blocked responses still require an explicit error and
reason. All four harnesses return `proposal` for full or partial selections,
`abstained` for completed research with no qualifying securities, or `blocked` only when portfolio
context or required research is unavailable. The latter requires `blocked_reason` of
`portfolio_unavailable` or `research_unavailable`. Partial allocations and abstentions require a note
and report. They save normal decisions and finish successfully without retries. Automation shows
abstentions in yellow and completed allocations in green. Actual execution,
research-access, and response-validation failures remain retryable. Successful recovery clears the
terminal error; blocked reports are retained. Existing historical failures are left unchanged.

Muse uses its persisted Meta account login and subscription. `META_API_KEY` is an optional alternative
and takes precedence when set, matching the Muse CLI. After authentication, each Muse worker process
checks Meta's authenticated Muse Code catalog once through the CLI, which handles account-token
exchange and renewal. Discovery checks readiness without starting an agent turn or writing model records.
Model definitions, execution IDs, and reasoning efforts are configured explicitly in the admin Models
section for every harness. Restarting or redeploying never recreates deleted models or restores removed
harness capabilities. Existing model records and evaluation history are preserved.

OpenCode runs via `opencode run --format json` with web research and the same read-only Arena and
Massive MCP tools. Shell execution, file access/modification, delegation, and interactive questions
are denied. Each attempt starts a fresh session in a temporary workspace; sharing is disabled.
The worker validates only the final completed assistant message before submitting a decision.

OpenCode models are managed manually. In **Models**, enable OpenCode for a model and enter its
`provider/model` execution ID. Add optional variant names one per line; agents choose from that list.
Leave the list empty to use OpenCode's default. Provider model IDs may contain additional slashes.
The worker uses native `opencode models --verbose` for readiness and to check the selected model's
tool support and variant before execution, without importing models or starting inference.
Readiness means OpenCode exposes a tool-capable model; actual provider access is checked during
execution, and authentication failures appear on the failed run.

All providers configured in OpenCode are supported, using its saved credentials or native provider
environment variables (including `OPENAI_API_KEY`). Configure providers in
`/var/lib/opencode/config/opencode/opencode.json` (JSONC is also supported). Native configuration and
login files are preserved; Arena applies its MCP and permission settings through a runtime overlay.
Project instructions, Claude Code context, and external skills are disabled for evaluation.

Antigravity runs through `agy --input-format stream-json --output-format stream-json --json-schema`
using its persisted Google account login. Each attempt sends one complete prompt through stdin,
avoiding operating-system argument limits. Its dedicated `AGY_HOME` is passed through the native
`--gemini_dir` option;
`HOME` is unchanged. Arena replaces only `antigravity-cli/settings.json` and `config/mcp_config.json`
in that directory, preserving native login and conversation storage. Evaluations use temporary
workspaces, allow web reads and the same read-only Arena/Massive MCP tools, deny shell commands,
file access and browser interaction, and disable slash-command expansion. Unapproved tools are
rejected by headless mode. The worker requires one completed result, validates its `structured_output`,
and rejects incomplete results and print timeouts, even when the CLI reports `SUCCESS` with exit code zero.
The generation schema omits the nullable `blocked_reason` enum because Gemini rejects null enum
entries. Arena's unchanged proposal validator still enforces the exact allowed reasons and status rules.

Antigravity model capabilities are configured manually in **Models** using native model IDs.
`agy --gemini_dir=/var/lib/agy models` lists available variants; base IDs such as
`gemini-3.8-flash` also work with a separate `low`, `medium`, or `high` agent effort.
Effort-suffixed IDs must match the agent's effort. Model discovery checks readiness before each
attempt without importing model records or requiring exact catalog membership. Native execution
validates the model-and-effort combination and actual model access. The integration's
headless output, isolated login, and local/authenticated HTTP MCP contracts were checked with
Antigravity CLI 1.2.2. See the [official headless documentation](https://antigravity.google/docs/cli/headless/).

Authentication and runtime health are shown separately per harness. Login shows a neutral
“Checking…” badge while a worker is starting, before its authentication check completes. Each worker
checks its CLI's version and login at startup, then again only after a failed attempt or while it is
not ready and has work, meaning automation is enabled and the harness has an enabled portfolio in
an evaluated version or an unfinished run. Paused arenas therefore start no harness processes; a
login made while paused shows once evaluation resumes. The concurrency
setting applies separately to each harness across all of its workers: a limit of 8 permits up to 8
Codex, 8 Muse Code, 8 OpenCode, and 8 Antigravity evaluations at once. Runs awaiting cancellation count against their
harness's limit until they stop. An unavailable harness does not stop the other harnesses' evaluations.

Runtime credentials are deployment-only: `MASSIVE_API_KEY` is passed to both the web process for
valuations and the worker for research, while the internal worker bearer token is generated in
memory at startup. Database and OIDC secrets are excluded from worker and CLI environments.
Worker control, submission, and failure requests carry the claimed attempt number; requests from
superseded attempts cannot change the replacement run.

### Upgrading to versioned experiments

Migration `0027` requires a database backup and a deployment cutover with old evaluator workers
stopped or drained. It preserves ordinary portfolio IDs, decisions, schedules, prompts and evaluation
history. Portfolios using model slug `gpt-5-6-sol` enter paused **v1**; newer portfolios enter enabled
**v2**. All surviving previously archived records become usable. It permanently removes Meta
portfolios, their decisions/runs, synthesis prompts, families and batches; ordinary source runs remain.
It removes archive/cost/common-policy fields, backfills closing execution and permanent timing locks,
and copies the configured closing queue offset to the new opening offset. Historical prompt revision
references remain unknown (`null`); new claims record them. Duplicate agent execution profiles cause
an explicit migration failure rather than silently merging audit identities.

Cached prices are cleared once so the refresher rebuilds both opening and closing history. Results
are recomputed without transaction costs. The migration is destructive and cannot be downgraded;
rollback requires restoring the backup. Historical migrations remain in the repository for upgrading
older installations.

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt

# Backend (needs a PostgreSQL, e.g.:
#   podman run -d --name arena-pg -e POSTGRES_PASSWORD=arena -e POSTGRES_DB=arena \
#     -p 5432:5432 postgres:16-alpine)
export DATABASE_URL=postgresql://postgres:arena@localhost:5432/arena
export ARENA_PUBLIC_URL=http://localhost:5173
export ARENA_OIDC_ISSUER_URL=https://identity.example.com/application/o/portfolio-arena
export ARENA_OIDC_CLIENT_ID=portfolio-arena-local
export ARENA_OIDC_CLIENT_SECRET=set-locally
export ARENA_OIDC_STATE_SECRET="$(openssl rand -hex 32)"
export MASSIVE_API_KEY=set-locally
cd backend && ../.venv/bin/uvicorn app.main:app --reload

# Frontend dev server (proxies /api to :8000)
cd frontend && npm install && npm run dev
```

### Tests

```sh
cd backend && ../.venv/bin/python -m pytest        # valuation engine, calendar, API
cd frontend && npm run test                        # warning-state unit tests
cd frontend && npm run check && npm run build      # svelte-check + production build
cd frontend && npm run format                      # Prettier (format:check to verify only)
```

API tests start a throwaway Postgres directly with rootless Podman, using an explicit keep-id user
mapping so the official image can initialize its data directory. Set `TEST_DATABASE_URL` to reuse
an existing database instead. Massive is stubbed in application tests; dedicated provider tests use
an in-memory HTTP transport, so nothing hits the network.

## Coolify Deployment

- Create one application from `kaufmann-dev/portfolio-arena` with Build Pack `Railpack` and Base
  Directory `/`.
- Attach a PostgreSQL resource, configure a public domain, and set the health-check path to
  `/api/health`.
- Add persistent storage at `/var/lib/codex`. After the first deployment, open the application's
  terminal and run `CODEX_HOME=/var/lib/codex codex login --device-auth`; the login survives
  redeployments in that volume.
- Add persistent storage at `/var/lib/muse`. Run `XDG_CONFIG_HOME=/var/lib/muse muse login` in the
  application terminal, or set `META_API_KEY` for the worker. Add the desired Muse model execution IDs
  and supported reasoning efforts in the admin Models section; login does not create model records.
- Add persistent storage at `/var/lib/opencode`. In the application terminal, run
  `XDG_CONFIG_HOME=/var/lib/opencode/config XDG_DATA_HOME=/var/lib/opencode/data opencode auth login`
  for the desired providers, or set their native API-key environment variables. OpenCode stores its
  login under `data/opencode/auth.json`; its `config`, `cache`, and `state` directories share the volume.
  Add only the desired OpenCode model capabilities in the admin **Models** tab.
- Add persistent storage at `/var/lib/agy`. In the application terminal run
  `agy --gemini_dir=/var/lib/agy` once to complete Google sign-in. The login is stored natively under
  `antigravity-cli/` in that volume. Add desired Antigravity capabilities in **Models** using IDs
  from `agy --gemini_dir=/var/lib/agy models`, or a native base ID with a separate agent effort.
- Set the required variables below. Coolify injects `PORT`; no custom start command or Dockerfile is
  needed.
- Deploy. The tracked `railpack.json` adds Node 24 to Railpack's Python plan, builds the SPA, puts
  `node_modules/.bin` on `PATH`, and starts one supervisor that runs migrations,
  FastAPI, the scheduler, and the evaluator worker automatically.
- Image builds run `npm run update:harnesses` to install the latest stable Codex, Muse Code,
  OpenCode, and Antigravity CLIs. Codex and OpenCode npm packages are refreshed together to retain
  both executables. Installer failures fail the build; container startup uses the installed binaries
  without downloading updates. Rebuild without cache to pick up subsequent CLI releases.
  The runtime image adds `bubblewrap` for Linux sandboxing and `curl` for Coolify's health check;
  Railpack's build image provides `curl` for the Muse and Antigravity installers.
- When replacing the former two-application setup, stop the old standalone evaluator before
  deploying this version so both schedulers cannot create work during the cutover.

### Environment Variables

**Required**

Web app:

| Variable                   | Purpose                                                               |
| -------------------------- | --------------------------------------------------------------------- |
| `DATABASE_URL`             | PostgreSQL connection URL                                             |
| `ARENA_PUBLIC_URL`         | Canonical externally reachable origin, with no path (**required**)    |
| `ARENA_OIDC_ISSUER_URL`    | OIDC issuer URL used for discovery (**required**)                     |
| `ARENA_OIDC_CLIENT_ID`     | Confidential OIDC client ID (**required**)                            |
| `ARENA_OIDC_CLIENT_SECRET` | Confidential OIDC client secret (**required**)                        |
| `ARENA_OIDC_STATE_SECRET`  | Random secret of at least 32 characters for OIDC state (**required**) |
| `MASSIVE_API_KEY`          | Massive credential used for web valuations and evaluator research     |

**Optional**

Web app:

| Variable                        | Default             | Purpose                                                                                  |
| ------------------------------- | ------------------- | ---------------------------------------------------------------------------------------- |
| `ARENA_DB_CONNECT_RETRIES`      | `30`                | Retries before failing startup                                                           |
| `ARENA_DB_CONNECT_RETRY_DELAY`  | `2.0`               | Seconds between retries                                                                  |
| `ARENA_PRICE_CACHE_TTL_SECONDS` | `3600`              | Seconds before a price refresh is due                                                    |
| `CODEX_HOME`                    | `/var/lib/codex`    | Codex authentication and generated config dir                                            |
| `MUSE_CONFIG_HOME`              | `/var/lib/muse`     | Muse XDG config root; login and generated config are under `muse/`                       |
| `OPENCODE_HOME`                 | `/var/lib/opencode` | OpenCode root for XDG config, data/authentication, cache, and state                      |
| `AGY_HOME`                      | `/var/lib/agy`      | Antigravity native login, generated settings/MCP configuration, and conversation storage |
| `META_API_KEY`                  | unset               | Optional Muse credential instead of a persisted Meta login                               |
| `PORT`                          | `8000`              | Listen port; normally injected by Coolify                                                |

## Non-goals

No broker integration, mixed long/short or market-neutral books,
leverage, broker-native borrow availability, margin, borrow or financing fees, options/futures,
intraday quotes beyond opening/closing boundaries, cash positions,
application-managed user accounts, external notifications, or historical backtesting.
