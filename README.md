# Portfolio Arena

[Quick Start](#quick-start) · [Tracks and Scoring](#tracks-and-scoring) · [MCP Server](#mcp-server) · [Authentication Setup](#authentication-setup) · [Coolify Deployment](#coolify-deployment) · [Agents Guide][agents]

A self-hosted web app for running long-term LLM stock-selection experiments across all-long and all-short portfolios compared against a direction-matched SPY reference. It integrates Codex, Muse Code, OpenCode, and Antigravity evaluator workers with an OIDC-protected admin UI and an OAuth 2.1 MCP server.

## Quick Start

Requires Python 3.12, Node 24, PostgreSQL (or Podman), a [Massive](https://massive.com) API key, and an OIDC provider.

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt

# Start PostgreSQL (example with Podman)
podman run -d --name arena-pg -e POSTGRES_PASSWORD=arena -e POSTGRES_DB=arena \
  -p 5432:5432 postgres:16-alpine

export DATABASE_URL=postgresql://postgres:arena@localhost:5432/arena
export ARENA_PUBLIC_URL=http://localhost:5173
export ARENA_OIDC_ISSUER_URL=https://identity.example.com/application/o/portfolio-arena
export ARENA_OIDC_CLIENT_ID=portfolio-arena-local
export ARENA_OIDC_CLIENT_SECRET=set-locally
export ARENA_OIDC_STATE_SECRET="$(openssl rand -hex 32)"
export MASSIVE_API_KEY=set-locally

cd backend && ../.venv/bin/uvicorn app.main:app --reload
```

In a second terminal, start the Vite dev server (proxies `/api` to `:8000`):

```sh
cd frontend && npm install && npm run dev
```

### Verification

| Check           | Command                                         | Notes                                                                    |
| --------------- | ----------------------------------------------- | ------------------------------------------------------------------------ |
| Backend tests   | `cd backend && ../.venv/bin/python -m pytest`   | Uses rootless Podman Postgres or `TEST_DATABASE_URL`; Massive is stubbed |
| Backend lint    | `cd backend && ../.venv/bin/ruff check .`       | Formatting via `ruff format --check .`                                   |
| Frontend tests  | `cd frontend && npm run test`                   | Vitest unit tests                                                        |
| Frontend build  | `cd frontend && npm run check && npm run build` | `svelte-check` + production bundle in `frontend/dist/`                   |
| Frontend format | `cd frontend && npm run format:check`           | Prettier check                                                           |

## Tracks and Scoring

Each Arena version preserves an experiment with its own evaluation switch and contains **Managed** and **Rebuilt** tracks split into **Long** and **Short** arenas.

| Track   | Portfolio state                                         | Horizon                                     | Default sizing     | Unused weight         |
| ------- | ------------------------------------------------------- | ------------------------------------------- | ------------------ | --------------------- |
| Managed | Retains holdings and handoff notes between decisions    | Continuous until next decision              | 10–25% per ticker  | Direction-matched SPY |
| Rebuilt | Independent daily signals with no prior portfolio state | Tested across H0.5–H20 (half-session steps) | 10–100% per ticker | Direction-matched SPY |

- **Versions and pauses:** New versions start empty and paused; global, version, and portfolio switches must all allow evaluation. Pausing a version caps its Managed valuation one trading day after the last decision until resumed.
- **Execution timing:** Portfolios lock permanently to before-open or before-close evaluation at their first decision. Manual submissions target the next matching boundary and never backdate.
- **Abstentions and failures:** Zero qualifying selections record a successful, explained abstention with 100% SPY reference exposure; technical failures make no decision and retain existing holdings.
- **Instruments:** USD-denominated common stocks (`CS`), ADRs (`ADRC`), and ETFs (`ETF`) priced via Massive split-adjusted daily aggregates and cumulative dividend factors. Leverage, cash, options, futures, crypto, and mixed long/short books are rejected.

## MCP Server

The streamable-HTTP [MCP](https://modelcontextprotocol.io) endpoint is `/mcp`, protected by OAuth 2.1 Authorization Code + PKCE (`S256`) and Dynamic Client Registration. **Admin → MCP** provides the server URL, client snippets (Claude Code, Codex, Claude, ChatGPT), and connected-app revocation.

```sh
claude mcp add -s user --transport http portfolio-arena https://<your-domain>/mcp
```

Run `/mcp` in Claude Code and choose **Authenticate** to approve access in your browser.

| Scope              | Access                                                                         |
| ------------------ | ------------------------------------------------------------------------------ |
| `arena:read`       | Portfolios, results, prompts, agents, models, settings, and evaluation history |
| `decisions:write`  | Create, edit, and delete managed allocations and rebuilt signals               |
| `arena:configure`  | Versions, portfolios, agents, models, prompts, settings, and portfolio resets  |
| `evaluator:manage` | Evaluator settings and starting, cancelling, retrying, or deleting runs        |

## Authentication Setup

Admin login uses OIDC Authorization Code + PKCE (`S256`) with server-side opaque sessions; provider policy defines who is admitted.

- **Public Client:** Off (the backend stores a client secret)
- **Callback URL:** `/api/auth/callback`
- **Logout Callback URL:** `/api/auth/logged-out`
- **Required variables:** `ARENA_PUBLIC_URL`, `ARENA_OIDC_ISSUER_URL`, `ARENA_OIDC_CLIENT_ID`, `ARENA_OIDC_CLIENT_SECRET`, `ARENA_OIDC_STATE_SECRET`

## Coolify Deployment

- Create one application with Build Pack `Railpack` and Base Directory `/`.
- Attach a PostgreSQL resource, configure a public domain, and set the health-check path to `/api/health`.
- Mount persistent volumes and authenticate the harnesses you plan to use from the application terminal:

| Harness     | Persistent volume   | Authentication                                                                                                             |
| ----------- | ------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| Codex       | `/var/lib/codex`    | `CODEX_HOME=/var/lib/codex codex login --device-auth`                                                                      |
| Muse Code   | `/var/lib/muse`     | `XDG_CONFIG_HOME=/var/lib/muse muse login` (or set `META_API_KEY`)                                                         |
| OpenCode    | `/var/lib/opencode` | `XDG_CONFIG_HOME=/var/lib/opencode/config XDG_DATA_HOME=/var/lib/opencode/data opencode auth login` (or provider env vars) |
| Antigravity | `/var/lib/agy`      | `agy --gemini_dir=/var/lib/agy` (list models with `agy --gemini_dir=/var/lib/agy models`)                                  |

- Set the required environment variables below. Coolify injects `PORT`; `railpack.json` installs Node 24, builds the SPA, installs the harness CLIs via `npm run update:harnesses`, and starts one supervisor running migrations, FastAPI, the scheduler, and the evaluator workers.

### Environment Variables

**Required**

| Variable                   | Purpose                                                           |
| -------------------------- | ----------------------------------------------------------------- |
| `DATABASE_URL`             | PostgreSQL connection URL                                         |
| `ARENA_PUBLIC_URL`         | Canonical externally reachable origin, with no path               |
| `ARENA_OIDC_ISSUER_URL`    | OIDC issuer URL used for discovery                                |
| `ARENA_OIDC_CLIENT_ID`     | Confidential OIDC client ID                                       |
| `ARENA_OIDC_CLIENT_SECRET` | Confidential OIDC client secret                                   |
| `ARENA_OIDC_STATE_SECRET`  | Random secret of at least 32 characters for OIDC state            |
| `MASSIVE_API_KEY`          | Massive credential used for web valuations and evaluator research |

**Optional**

| Variable                        | Default             | Purpose                                                          |
| ------------------------------- | ------------------- | ---------------------------------------------------------------- |
| `ARENA_DB_CONNECT_RETRIES`      | `30`                | Retries before failing startup                                   |
| `ARENA_DB_CONNECT_RETRY_DELAY`  | `2.0`               | Seconds between retries                                          |
| `ARENA_PRICE_CACHE_TTL_SECONDS` | `3600`              | Seconds before a price refresh is due                            |
| `CODEX_HOME`                    | `/var/lib/codex`    | Codex authentication and generated config directory              |
| `MUSE_CONFIG_HOME`              | `/var/lib/muse`     | Muse XDG config root (`muse/` lives underneath)                  |
| `OPENCODE_HOME`                 | `/var/lib/opencode` | OpenCode root for XDG config, data/auth, cache, and state        |
| `AGY_HOME`                      | `/var/lib/agy`      | Antigravity native login, settings/MCP config, and conversations |
| `META_API_KEY`                  | unset               | Optional Muse credential instead of a persisted Meta login       |
| `PORT`                          | `8000`              | Listen port (injected by Coolify)                                |

[agents]: AGENTS.md
