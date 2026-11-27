<script lang="ts">
  import { onMount } from "svelte";

  import { apiJson, del } from "../api/client";
  import type { ConnectedAppOut, ConnectedAppsResponse } from "../api/types";
  import { fmtDateTime } from "../format";
  import CopyField from "./CopyField.svelte";
  import ConfirmDialog from "./ui/ConfirmDialog.svelte";

  interface Props {
    onNotice: (message: string) => void;
  }

  const SERVER_NAME = "portfolio-arena";

  let { onNotice }: Props = $props();
  let mcpUrl = $state(typeof window === "undefined" ? "" : `${window.location.origin}/mcp`);
  let apps = $state.raw<ConnectedAppOut[]>([]);
  let loading = $state(true);
  let loadError = $state("");
  let pendingRevoke = $state.raw<ConnectedAppOut | null>(null);
  let confirmOpen = $state(false);
  let revoking = $state(false);
  let revokeError = $state("");

  const claudeCode = $derived(`claude mcp add -s user --transport http ${SERVER_NAME} ${mcpUrl}`);
  const codex = $derived(`codex mcp add ${SERVER_NAME} --url ${mcpUrl}`);

  async function load() {
    loadError = "";
    try {
      const payload = await apiJson<ConnectedAppsResponse>("/api/oauth/apps");
      mcpUrl = payload.mcp_url;
      apps = payload.apps;
    } catch (e) {
      loadError = e instanceof Error ? e.message : "Could not load connected apps.";
    } finally {
      loading = false;
    }
  }

  function askRevoke(app: ConnectedAppOut) {
    revokeError = "";
    pendingRevoke = app;
    confirmOpen = true;
  }

  async function revoke() {
    const app = pendingRevoke;
    if (!app || revoking) return;
    revoking = true;
    revokeError = "";
    try {
      await del(`/api/oauth/apps/${encodeURIComponent(app.client_id)}`);
      confirmOpen = false;
      onNotice(`${app.name} can no longer use the MCP server.`);
      await load();
    } catch (e) {
      revokeError = e instanceof Error ? e.message : "Revoke failed.";
    } finally {
      revoking = false;
    }
  }

  onMount(() => {
    void load();
  });
</script>

<section class="card" aria-labelledby="mcp-heading">
  <h2 id="mcp-heading">MCP server</h2>
  <p class="muted intro">
    Add this URL as a remote MCP server (Streamable HTTP). The app opens a browser window where you sign in
    with the configured identity provider and approve its access. No API key is needed.
  </p>
  <CopyField value={mcpUrl} label="MCP URL" />

  <dl class="clients">
    <div>
      <dt>Claude Code</dt>
      <dd>
        <CopyField value={claudeCode} label="Claude Code command" />
        <p class="muted">Then run <code>/mcp</code> and choose Authenticate.</p>
      </dd>
    </div>
    <div>
      <dt>Codex</dt>
      <dd>
        <CopyField value={codex} label="Codex command" />
        <p class="muted">Then run <code>codex mcp login {SERVER_NAME}</code> to sign in.</p>
      </dd>
    </div>
    <div>
      <dt>Claude (web and desktop)</dt>
      <dd><p class="muted">Settings → Connectors → Add custom connector, then paste the MCP URL.</p></dd>
    </div>
    <div>
      <dt>ChatGPT</dt>
      <dd>
        <p class="muted">
          Settings → Apps &amp; Connectors → Advanced settings → enable Developer mode, then create a
          connector with the MCP URL and OAuth authentication.
        </p>
      </dd>
    </div>
  </dl>
</section>

<section class="card" aria-labelledby="apps-heading">
  <h2 id="apps-heading">Connected apps</h2>
  <p class="muted intro">
    Revoking removes the app's access immediately; it must be authorized again to use the MCP server.
  </p>
  {#if loadError}
    <div class="error-box" role="alert">{loadError}</div>
  {/if}
  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
  <div class="table-scroll" role="region" aria-label="Connected apps" tabindex="0">
    <table class="data-table apps-table">
      <caption class="visually-hidden">Connected apps</caption>
      <thead>
        <tr>
          <th scope="col">App</th>
          <th scope="col">Access</th>
          <th scope="col">Authorized</th>
          <th scope="col"><span class="visually-hidden">Actions</span></th>
        </tr>
      </thead>
      <tbody>
        {#each apps as app (app.client_id)}
          <tr>
            <td class="app-cell">
              <strong>{app.name}</strong>
              {#if app.uri}<span class="muted app-uri">{app.uri}</span>{/if}
            </td>
            <td>
              <ul class="scopes">
                {#each app.scopes as item (item.scope)}
                  <li><span class="badge">{item.scope}</span> {item.description}</li>
                {:else}
                  <li class="muted">No tool access</li>
                {/each}
              </ul>
            </td>
            <td class="num">{fmtDateTime(app.authorized_at)}</td>
            <td class="right">
              <button class="btn small danger" type="button" onclick={() => askRevoke(app)}>Revoke</button>
            </td>
          </tr>
        {:else}
          <tr>
            <td colspan="4" class="table-empty">
              {loading ? "Loading…" : "No apps connected yet — use the steps above to connect one."}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
</section>

<ConfirmDialog
  bind:open={confirmOpen}
  title={`Revoke ${pendingRevoke?.name ?? "app"}?`}
  description="It loses access to the MCP server immediately and must be authorized again to reconnect."
  confirmLabel="Revoke access"
  busy={revoking}
  error={revokeError}
  onConfirm={revoke}
/>

<style>
  .intro {
    margin: 0 0 14px;
    max-width: 70ch;
  }

  .clients {
    display: grid;
    gap: 16px;
    margin: 18px 0 0;
  }

  dt {
    margin-bottom: 6px;
    font-weight: 600;
  }

  dd {
    display: grid;
    gap: 6px;
    min-width: 0;
    margin: 0;
  }

  dd p {
    margin: 0;
  }

  .card + .card {
    margin-top: 16px;
  }

  .apps-table {
    min-width: 680px;
  }

  .app-cell strong,
  .app-uri {
    display: block;
    max-width: 260px;
    overflow-wrap: anywhere;
  }

  .app-uri {
    font-size: 12px;
  }

  .scopes {
    display: grid;
    gap: 4px;
    margin: 0;
    padding: 0;
    list-style: none;
  }
</style>
