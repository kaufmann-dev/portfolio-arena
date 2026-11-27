<script lang="ts">
  import { ShieldCheck } from "@lucide/svelte";
  import { onMount } from "svelte";

  import { ApiError, apiJson, postJson } from "../api/client";
  import type { OAuthAuthorizationOut, OAuthDecisionOut } from "../api/types";
  import { auth } from "../stores/auth.svelte";

  const request =
    typeof window === "undefined" ? "" : (new URLSearchParams(window.location.search).get("request") ?? "");
  const returnTo = typeof window === "undefined" ? "/" : window.location.pathname + window.location.search;
  const loginHref = `/api/auth/login?return_to=${encodeURIComponent(returnTo)}`;

  let details = $state.raw<OAuthAuthorizationOut | null>(null);
  let loadError = $state("");
  let pending = $state<"accept" | "deny" | null>(null);
  let decisionError = $state("");

  async function load() {
    if (!request) {
      loadError = "This authorization request is incomplete. Start again from the app.";
      return;
    }
    try {
      details = await apiJson<OAuthAuthorizationOut>(
        `/api/oauth/authorization?request=${encodeURIComponent(request)}`,
      );
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        window.location.assign(loginHref);
        return;
      }
      loadError = e instanceof Error ? e.message : "Could not load this authorization request.";
    }
  }

  async function decide(accept: boolean) {
    pending = accept ? "accept" : "deny";
    decisionError = "";
    try {
      const result = await postJson<OAuthDecisionOut>("/api/oauth/authorization", { request, accept });
      window.location.assign(result.redirect_url);
    } catch (e) {
      decisionError =
        e instanceof Error ? e.message : "The authorization request expired. Start again from the app.";
      pending = null;
    }
  }

  onMount(() => {
    void auth.restore().then(() => {
      if (!auth.isAuthenticated) window.location.assign(loginHref);
      else void load();
    });
  });
</script>

<div class="consent-wrap">
  <section class="card consent" aria-labelledby="consent-heading">
    {#if loadError}
      <h1 id="consent-heading">Authorization unavailable</h1>
      <div class="error-box" role="alert">{loadError}</div>
    {:else if !details}
      <h1 id="consent-heading" class="visually-hidden">Loading authorization request</h1>
      <div class="loading-block"><span class="spinner" aria-hidden="true"></span></div>
    {:else}
      <p class="eyebrow"><ShieldCheck size={15} aria-hidden="true" /> MCP authorization</p>
      <h1 id="consent-heading">Allow {details.client.name} to access Portfolio Arena?</h1>
      {#if details.client.uri}
        <p class="muted small">{details.client.uri}</p>
      {/if}
      <p class="muted">You will be returned to {details.redirect_host}.</p>

      <h2>It will be able to:</h2>
      <ul>
        {#each details.scopes as item (item.scope)}
          <li>{item.description}</li>
        {/each}
      </ul>

      {#if decisionError}
        <div class="error-box" role="alert">{decisionError}</div>
      {/if}

      <div class="actions">
        <button class="btn" type="button" disabled={pending !== null} onclick={() => decide(false)}>
          {pending === "deny" ? "Denying…" : "Deny"}
        </button>
        <button class="btn primary" type="button" disabled={pending !== null} onclick={() => decide(true)}>
          {pending === "accept" ? "Allowing…" : "Allow"}
        </button>
      </div>
      <p class="muted small">You can review or revoke this access at any time under Admin → MCP.</p>
    {/if}
  </section>
</div>

<style>
  .consent-wrap {
    display: flex;
    justify-content: center;
    padding: 40px 0;
  }

  .consent {
    width: 520px;
    max-width: 100%;
  }

  .eyebrow {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin: 0 0 8px;
    color: var(--text-secondary);
    font-size: 12px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }

  h1 {
    margin: 0 0 10px;
    font-size: 22px;
    line-height: 1.25;
    overflow-wrap: anywhere;
  }

  h2 {
    margin: 20px 0 8px;
    font-size: 14px;
  }

  p {
    margin: 0 0 6px;
    overflow-wrap: anywhere;
  }

  ul {
    display: grid;
    gap: 6px;
    margin: 0 0 16px;
    padding-left: 20px;
  }

  .small {
    font-size: 12.5px;
  }

  .actions {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 10px;
    margin: 16px 0 14px;
  }

  .actions .btn {
    min-width: 96px;
  }
</style>
