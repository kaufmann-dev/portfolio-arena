<script lang="ts">
  import { decisionOutcomeLabel } from "../allocation";
  import { apiJson, del, postJson, putJson } from "../api/client";
  import type {
    EvaluationQueueResponse,
    EvaluationRun,
    EvaluationRunsResponse,
    EvaluationRunStatus,
    EvaluatorDashboard,
    EvaluatorSettings,
    PortfolioEvaluatorConfig,
  } from "../api/types";
  import { fmtDateTime } from "../format";
  import ConfirmDialog from "./ui/ConfirmDialog.svelte";
  import SelectField, { type SelectOption } from "./ui/SelectField.svelte";
  import ToggleSwitch from "./ui/ToggleSwitch.svelte";

  const { versionId, onHistoryChange }: { versionId: number; onHistoryChange: () => Promise<void> } =
    $props();

  const PORTFOLIO_PAGE_SIZE = 5;
  const WEEKDAYS = [
    { value: 0, label: "Mon" },
    { value: 1, label: "Tue" },
    { value: 2, label: "Wed" },
    { value: 3, label: "Thu" },
    { value: 4, label: "Fri" },
  ];
  const RUN_STATUS_OPTIONS: SelectOption[] = [
    { value: "", label: "All statuses" },
    { value: "queued", label: "Queued" },
    { value: "running", label: "Running" },
    { value: "cancel_requested", label: "Cancelling" },
    { value: "succeeded", label: "Succeeded" },
    { value: "failed", label: "Failed" },
    { value: "cancelled", label: "Cancelled" },
    { value: "skipped", label: "Skipped" },
  ];

  interface ConfigDraft {
    enabled: boolean;
    weekdays: number[];
  }

  let visiblePortfolioCount = $state(PORTFOLIO_PAGE_SIZE);
  let dashboard = $state.raw<EvaluatorDashboard | null>(null);
  let settingsDraft = $state<EvaluatorSettings | null>(null);
  let configDrafts = $state<Record<number, ConfigDraft>>({});
  let runs = $state.raw<EvaluationRun[]>([]);
  let portfolioFilter = $state("");
  let statusFilter = $state<"" | EvaluationRunStatus>("");
  let nextCursor = $state<string | null>(null);
  let loading = $state(false);
  let savingSettings = $state(false);
  let busyAction = $state("");
  let error = $state("");
  let notice = $state("");
  let actionTarget = $state.raw<EvaluationRun | null>(null);
  let runAction = $state<"cancel" | "delete">("cancel");
  let actionDialogOpen = $state(false);
  let expandedRunIds = $state<number[]>([]);

  const visiblePortfolios = $derived(dashboard?.portfolios.slice(0, visiblePortfolioCount) ?? []);

  const enabledPortfolioIds = $derived(
    dashboard?.portfolios
      .filter((config) => config.enabled && !evaluatorBlocked(config))
      .map((config) => config.portfolio.id) ?? [],
  );
  const portfolioFilterOptions = $derived<SelectOption[]>([
    { value: "", label: "All portfolios" },
    ...(dashboard?.portfolios.map((config) => ({
      value: String(config.portfolio.id),
      label: `${config.portfolio.name} · ${config.portfolio.direction}`,
    })) ?? []),
  ]);

  function evaluatorBlocked(config: PortfolioEvaluatorConfig): boolean {
    return (
      !config.portfolio.version.evaluation_enabled ||
      (config.portfolio.prompt_mode === "managed" && Boolean(config.portfolio.is_liquidated))
    );
  }

  function retryBlocked(run: EvaluationRun): boolean {
    const config = dashboard?.portfolios.find((candidate) => candidate.portfolio.id === run.portfolio.id);
    return config ? !config.enabled || evaluatorBlocked(config) : true;
  }

  function toggleRunReport(runId: number): void {
    expandedRunIds = expandedRunIds.includes(runId)
      ? expandedRunIds.filter((candidate) => candidate !== runId)
      : [...expandedRunIds, runId];
  }

  function settingsBody(settings: EvaluatorSettings) {
    return {
      enabled: settings.enabled,
      max_concurrency: settings.max_concurrency,
      poll_seconds: settings.poll_seconds,
      attempt_timeout_seconds: settings.attempt_timeout_seconds,
      max_attempts: settings.max_attempts,
      queue_before_close_minutes: settings.queue_before_close_minutes,
      queue_before_open_minutes: settings.queue_before_open_minutes,
    };
  }

  function setDashboard(payload: EvaluatorDashboard) {
    dashboard = payload;
    settingsDraft = { ...payload.settings };
    configDrafts = Object.fromEntries(
      payload.portfolios.map((config) => [
        config.portfolio.id,
        {
          enabled: config.enabled,
          weekdays: [...config.weekdays],
        },
      ]),
    );
  }

  async function loadDashboard() {
    const payload = await apiJson<EvaluatorDashboard>(`/api/evaluator?version_id=${versionId}`);
    setDashboard(payload);
  }

  function query(cursor?: string): string {
    const params = new URLSearchParams({ limit: "25", version_id: String(versionId) });
    if (portfolioFilter) params.set("portfolio_id", portfolioFilter);
    if (statusFilter) params.set("status", statusFilter);
    if (cursor) params.set("cursor", cursor);
    return `/api/evaluation-runs?${params.toString()}`;
  }

  async function loadRuns(reset: boolean) {
    loading = true;
    error = "";
    try {
      const cursor = reset ? undefined : (nextCursor ?? undefined);
      const payload = await apiJson<EvaluationRunsResponse>(query(cursor));
      runs = reset ? payload.items : [...runs, ...payload.items];
      nextCursor = payload.next_cursor;
    } catch (e) {
      error = e instanceof Error ? e.message : "Could not load evaluation history.";
    } finally {
      loading = false;
    }
  }

  async function refresh() {
    loading = true;
    error = "";
    try {
      await Promise.all([loadDashboard(), loadRuns(true)]);
    } catch (e) {
      error = e instanceof Error ? e.message : "Could not load evaluator controls.";
    } finally {
      loading = false;
    }
  }

  async function persistSettings(): Promise<boolean> {
    if (!settingsDraft) return false;
    savingSettings = true;
    error = "";
    try {
      const saved = await putJson<EvaluatorSettings>(
        "/api/evaluator/settings",
        settingsBody($state.snapshot(settingsDraft)),
      );
      settingsDraft = { ...saved };
      if (dashboard) dashboard = { ...dashboard, settings: saved };
      notice = "Evaluator settings saved.";
      return true;
    } catch (e) {
      error = e instanceof Error ? e.message : "Could not save evaluator settings.";
      return false;
    } finally {
      savingSettings = false;
    }
  }

  async function saveSettings(event: SubmitEvent) {
    event.preventDefault();
    await persistSettings();
  }

  async function setEvaluatorEnabled(enabled: boolean) {
    if (!settingsDraft || settingsDraft.enabled === enabled) return;
    const previous = settingsDraft.enabled;
    settingsDraft.enabled = enabled;
    if (!(await persistSettings())) settingsDraft.enabled = previous;
  }

  function toggleWeekday(portfolioId: number, weekday: number) {
    const config = dashboard?.portfolios.find((item) => item.portfolio.id === portfolioId);
    if (config?.portfolio.prompt_mode === "rebuilt") return;
    const draft = configDrafts[portfolioId];
    if (!draft) return;
    draft.weekdays = draft.weekdays.includes(weekday)
      ? draft.weekdays.filter((day) => day !== weekday)
      : [...draft.weekdays, weekday].sort();
  }

  async function savePortfolio(config: PortfolioEvaluatorConfig) {
    const draft = configDrafts[config.portfolio.id];
    if (!draft) return;
    busyAction = `save-${config.portfolio.id}`;
    error = "";
    try {
      const saved = await putJson<PortfolioEvaluatorConfig>(
        `/api/evaluator/portfolios/${config.portfolio.id}`,
        $state.snapshot(draft),
      );
      if (dashboard) {
        dashboard = {
          ...dashboard,
          portfolios: dashboard.portfolios.map((item) =>
            item.portfolio.id === saved.portfolio.id ? saved : item,
          ),
        };
      }
      configDrafts[config.portfolio.id] = {
        enabled: saved.enabled,
        weekdays: [...saved.weekdays],
      };
      notice = `${config.portfolio.name} evaluator settings saved.`;
      await loadRuns(true);
    } catch (e) {
      error = e instanceof Error ? e.message : "Could not save portfolio evaluator settings.";
    } finally {
      busyAction = "";
    }
  }

  async function queueRuns(portfolioIds: number[], label: string) {
    if (!portfolioIds.length) return;
    busyAction = label;
    error = "";
    try {
      const response = await postJson<EvaluationQueueResponse>("/api/evaluator/runs", {
        portfolio_ids: portfolioIds,
      });
      const queued = response.items.filter((item) => item.action === "queued").length;
      const existing = response.items.filter((item) => item.action === "existing").length;
      const rejected = response.items.filter((item) => item.action === "rejected").length;
      notice = `${queued} queued${existing ? `, ${existing} already active` : ""}${rejected ? `, ${rejected} rejected` : ""}.`;
      await Promise.all([loadDashboard(), loadRuns(true)]);
    } catch (e) {
      error = e instanceof Error ? e.message : "Could not queue evaluations.";
    } finally {
      busyAction = "";
    }
  }

  function requestRunAction(run: EvaluationRun, action: "cancel" | "delete") {
    error = "";
    actionTarget = run;
    runAction = action;
    actionDialogOpen = true;
  }

  async function confirmRunAction() {
    const run = actionTarget;
    const action = runAction;
    if (!run || busyAction) return;
    busyAction = `${action}-${run.id}`;
    error = "";
    try {
      if (action === "delete") {
        await del(`/api/evaluator/runs/${run.id}`);
        expandedRunIds = expandedRunIds.filter((id) => id !== run.id);
        notice = `Evaluation #${run.id} and its result deleted.`;
        await onHistoryChange();
      } else {
        await postJson(`/api/evaluator/runs/${run.id}/cancel`, {});
        notice = `Cancellation requested for run #${run.id}.`;
      }
      await Promise.all([loadDashboard(), loadRuns(true)]);
      actionDialogOpen = false;
      actionTarget = null;
    } catch (e) {
      error = e instanceof Error ? e.message : `Could not ${action} evaluation.`;
    } finally {
      busyAction = "";
    }
  }

  function setPortfolioFilter(value: string) {
    portfolioFilter = value;
    void loadRuns(true);
  }

  function setStatusFilter(value: string) {
    statusFilter = value as "" | EvaluationRunStatus;
    void loadRuns(true);
  }

  async function retryRun(run: EvaluationRun) {
    busyAction = `retry-${run.id}`;
    error = "";
    try {
      await apiJson(`/api/evaluator/runs/${run.id}/retry`, { method: "POST" });
      notice = `Retry queued for run #${run.id}.`;
      await Promise.all([loadDashboard(), loadRuns(true)]);
    } catch (e) {
      error = e instanceof Error ? e.message : "Could not retry evaluation.";
    } finally {
      busyAction = "";
    }
  }

  function statusClass({ status, outcome }: EvaluationRun): string {
    if (status === "succeeded") return outcome === "abstained" ? "warn" : "success";
    if (status === "failed" || status === "cancelled") return "neg";
    if (status === "running" || status === "cancel_requested") return "warn";
    if (status === "queued") return "accent";
    return "";
  }

  function cadenceLabel(config: PortfolioEvaluatorConfig): string {
    const weekdays = configDrafts[config.portfolio.id]?.weekdays ?? [];
    if (weekdays.length === 0) return "Manual only";
    if (weekdays.length === 5) return "Every trading day";
    return weekdays.map((day) => WEEKDAYS.find((item) => item.value === day)?.label).join(", ");
  }

  void refresh();
</script>

<div class="automation-stack">
  <section class="card">
    <div class="section-head panel-head">
      <div>
        <h2>Evaluator runtime</h2>
        <p class="muted">The website, scheduler, and harness workers are deployed as one application.</p>
      </div>
      <button class="btn small" type="button" onclick={refresh} disabled={loading}>Refresh</button>
    </div>

    {#if dashboard}
      {#each dashboard.runtime.harnesses as runtime (runtime.harness)}
        <section aria-labelledby={`runtime-${runtime.harness}`}>
          <h3 id={`runtime-${runtime.harness}`} class="runtime-heading">{runtime.harness_name}</h3>
          <div class="runtime-grid">
            <div>
              <span class="runtime-label">Worker</span>
              <span
                class={[
                  "badge",
                  !runtime.online || ["error", "configuration_error"].includes(runtime.status)
                    ? "neg"
                    : runtime.status === "authentication_required"
                      ? "warn"
                      : ["idle", "running"].includes(runtime.status)
                        ? "success"
                        : "",
                ]}
              >
                {runtime.online ? runtime.status : "offline"}
              </span>
            </div>
            <div>
              <span class="runtime-label">Login</span>
              <span
                class={[
                  "badge",
                  runtime.status === "starting" ? "" : runtime.authenticated ? "success" : "warn",
                ]}
              >
                {runtime.status === "starting" ? "checking…" : runtime.authenticated ? "ready" : "required"}
              </span>
            </div>
            <div>
              <span class="runtime-label">Version</span>
              <span class="num">{runtime.harness_version ?? "—"}</span>
            </div>
            <div>
              <span class="runtime-label">Active</span>
              <span class="num">{runtime.active_run_count}</span>
            </div>
            <div>
              <span class="runtime-label">Heartbeat</span>
              <span class="num">{fmtDateTime(runtime.last_heartbeat_at)}</span>
            </div>
          </div>
          {#if runtime.last_error}
            <div class="error-box runtime-error" role="alert">{runtime.last_error}</div>
          {/if}
        </section>
      {/each}
      <div class="runtime-actions">
        <ToggleSwitch
          label="Evaluator enabled"
          checked={settingsDraft?.enabled ?? false}
          disabled={!settingsDraft || savingSettings}
          onCheckedChange={setEvaluatorEnabled}
        />
        <button
          class="btn primary"
          type="button"
          onclick={() => queueRuns(enabledPortfolioIds, "run-all")}
          disabled={!settingsDraft?.enabled || enabledPortfolioIds.length === 0 || busyAction === "run-all"}
        >
          {busyAction === "run-all" ? "Queueing…" : "Run all now"}
        </button>
      </div>
    {:else if loading}
      <div class="loading-block compact"><span class="spinner" aria-hidden="true"></span></div>
    {/if}
  </section>

  {#if settingsDraft}
    <section class="card">
      <div class="section-head panel-head">
        <div>
          <h2>Global evaluator settings</h2>
          <p class="muted">
            Active runs keep their captured timeout and attempt limit. Due runs enter the queue at the
            configured offset, but polling and concurrency can delay their start. Once queued, they may start
            or finish after their scheduled open or close.
          </p>
        </div>
      </div>
      <form onsubmit={saveSettings}>
        <div class="settings-grid">
          <div class="field">
            <label for="eval-concurrency">Concurrency per harness</label>
            <input
              id="eval-concurrency"
              type="number"
              min="1"
              max="20"
              aria-describedby="eval-concurrency-help"
              bind:value={settingsDraft.max_concurrency}
            />
            <small id="eval-concurrency-help" class="muted">
              For example, 8 allows 8 Codex and 8 Muse Code runs at once.
            </small>
          </div>
          <div class="field">
            <label for="eval-poll">Poll seconds</label>
            <input id="eval-poll" type="number" min="10" max="300" bind:value={settingsDraft.poll_seconds} />
          </div>
          <div class="field">
            <label for="eval-timeout">Attempt timeout</label>
            <input
              id="eval-timeout"
              type="number"
              min="60"
              max="7200"
              bind:value={settingsDraft.attempt_timeout_seconds}
            />
          </div>
          <div class="field">
            <label for="eval-attempts">Automatic attempts</label>
            <input id="eval-attempts" type="number" min="1" max="5" bind:value={settingsDraft.max_attempts} />
          </div>
          <div class="field">
            <label for="eval-queue-open">Queue before open (min)</label>
            <input
              id="eval-queue-open"
              type="number"
              min="15"
              max="240"
              bind:value={settingsDraft.queue_before_open_minutes}
            />
          </div>
          <div class="field">
            <label for="eval-queue">Queue before close (min)</label>
            <input
              id="eval-queue"
              type="number"
              min="15"
              max="240"
              bind:value={settingsDraft.queue_before_close_minutes}
            />
          </div>
        </div>
        <button class="btn primary" type="submit" disabled={savingSettings}>
          {savingSettings ? "Saving…" : "Save global settings"}
        </button>
      </form>
    </section>
  {/if}

  {#if dashboard}
    <section class="card">
      <div class="section-head panel-head">
        <div>
          <h2>Portfolio automation</h2>
          <p class="muted">
            Rebuilt portfolios run every trading day. Managed portfolios retain a configurable weekday
            cadence; selected weekdays shift to the next trading day on market holidays.
          </p>
        </div>
      </div>
      <div class="portfolio-configs">
        {#each visiblePortfolios as config (config.portfolio.id)}
          {const draft = $derived(configDrafts[config.portfolio.id])}
          {#if draft}
            <article class="portfolio-config">
              <div class="config-head">
                <div>
                  <div class="config-title">
                    <strong>{config.portfolio.name}</strong>
                    <span class="badge">{config.portfolio.direction}</span>
                    <span class="badge">
                      {config.portfolio.execution_boundary === "open" ? "Open" : "Close"}
                    </span>
                    {#if !config.portfolio.version.evaluation_enabled}<span class="badge">
                        Version paused
                      </span>{/if}
                    {#if config.portfolio.is_liquidated}
                      <span class="badge neg">
                        {config.portfolio.prompt_mode === "rebuilt" ? "policy liquidated" : "liquidated"}
                      </span>
                    {/if}
                  </div>
                  <div class="muted num">{config.portfolio.slug}</div>
                  <div class="muted">
                    {config.agent.name} · {config.agent.execution_model_id}
                    {#if config.agent.reasoning_effort}
                      · {config.agent.reasoning_effort}
                    {/if}
                  </div>
                </div>
                <ToggleSwitch label="Enabled" bind:checked={draft.enabled} />
              </div>
              {#if config.portfolio.prompt_mode === "managed" && config.portfolio.is_liquidated}
                <p class="liquidation-note">
                  This managed portfolio is liquidated. Automated and manual evaluator runs are disabled.
                </p>
              {:else if config.portfolio.prompt_mode === "rebuilt" && config.portfolio.is_liquidated}
                <p class="liquidation-note contextual">
                  The selected rebuilt policy is liquidated. Independent daily signals continue to feed other
                  policies and future cohorts.
                </p>
              {/if}
              <div class="config-fields">
                <div class="field">
                  <span class="field-label">Automatic days</span>
                  <div class="weekday-group" aria-label={`Automatic days for ${config.portfolio.name}`}>
                    {#each WEEKDAYS as weekday (weekday.value)}
                      <button
                        type="button"
                        class={["weekday", { selected: draft.weekdays.includes(weekday.value) }]}
                        aria-pressed={draft.weekdays.includes(weekday.value)}
                        disabled={config.portfolio.prompt_mode === "rebuilt"}
                        title={config.portfolio.prompt_mode === "rebuilt"
                          ? "Rebuilt signals are required every trading day"
                          : undefined}
                        onclick={() => toggleWeekday(config.portfolio.id, weekday.value)}
                      >
                        {weekday.label}
                      </button>
                    {/each}
                  </div>
                  <div class="muted cadence">{cadenceLabel(config)}</div>
                </div>
              </div>
              <div class="config-actions">
                <button
                  class="btn small"
                  type="button"
                  onclick={() => savePortfolio(config)}
                  disabled={busyAction === `save-${config.portfolio.id}`}
                >
                  {busyAction === `save-${config.portfolio.id}` ? "Saving…" : "Save"}
                </button>
                <button
                  class="btn small primary"
                  type="button"
                  onclick={() => queueRuns([config.portfolio.id], `run-${config.portfolio.id}`)}
                  disabled={!settingsDraft?.enabled || !draft.enabled || evaluatorBlocked(config)}
                >
                  {busyAction === `run-${config.portfolio.id}` ? "Queueing…" : "Run now"}
                </button>
              </div>
            </article>
          {/if}
        {/each}
      </div>
      <div class="more portfolio-pagination">
        <span class="muted num" role="status">
          {visiblePortfolios.length} of {dashboard.portfolios.length} portfolios shown
        </span>
        {#if visiblePortfolios.length < dashboard.portfolios.length}
          <button
            class="btn"
            type="button"
            aria-label="Load more portfolios"
            onclick={() => (visiblePortfolioCount += PORTFOLIO_PAGE_SIZE)}
          >
            Load more
          </button>
        {/if}
      </div>
    </section>
  {/if}

  <section class="card">
    <div class="section-head panel-head">
      <div>
        <h2>Evaluation history</h2>
        <p class="muted">Scheduled, immediate, and retry runs share one auditable queue.</p>
      </div>
      <button class="btn small" type="button" onclick={() => loadRuns(true)} disabled={loading}>
        Refresh
      </button>
    </div>

    <div class="filters" role="group" aria-label="Evaluation run filters">
      <SelectField
        id="run-portfolio"
        label="Portfolio"
        options={portfolioFilterOptions}
        value={portfolioFilter}
        placeholder="All portfolios"
        onValueChange={setPortfolioFilter}
      />
      <SelectField
        id="run-status"
        label="Status"
        options={RUN_STATUS_OPTIONS}
        value={statusFilter}
        placeholder="All statuses"
        onValueChange={setStatusFilter}
      />
    </div>

    {#if notice}
      <div class="notice-box" role="status">{notice}</div>
    {/if}
    {#if error}
      <div class="error-box" role="alert">{error}</div>
    {/if}

    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="table-scroll" role="region" aria-label="Automated portfolio evaluation runs" tabindex="0">
      <table class="data-table runs-table">
        <caption class="visually-hidden">Automated portfolio evaluation runs, newest first</caption>
        <colgroup>
          <col class="run-column" />
          <col class="portfolio-column" />
          <col class="model-column" />
          <col class="status-column" />
          <col class="attempts-column" />
          <col class="finished-column" />
          <col />
          <col class="actions-column" />
        </colgroup>
        <thead>
          <tr>
            <th scope="col">Run</th>
            <th scope="col">Portfolio</th>
            <th scope="col">Model</th>
            <th scope="col">Status</th>
            <th scope="col" class="right">Attempts</th>
            <th scope="col">Finished</th>
            <th scope="col">Result</th>
            <th scope="col">Actions</th>
          </tr>
        </thead>
        <tbody aria-live="polite">
          {#each runs as run (run.id)}
            {const reportOpen = $derived(expandedRunIds.includes(run.id))}
            <tr>
              <td>
                <span class="badge">{run.trigger_kind}</span>
                <div class="cell-line muted num">
                  {run.scheduled_for
                    ? `Scheduled ${fmtDateTime(run.scheduled_boundary?.timestamp)}`
                    : `#${run.id}`}
                </div>
                <div class="cell-line muted">
                  {run.execution_boundary === "open" ? "Opening price" : "Closing price"}
                </div>
              </td>
              <td>
                <strong class="cell-line">{run.portfolio.name}</strong>
                <span class="badge">{run.portfolio.direction}</span>
                <div class="cell-line muted num">{run.portfolio.slug}</div>
              </td>
              <td>
                <span class="cell-line">{run.execution_model_id}</span>
                <div class="cell-line muted num">
                  {run.harness}{run.reasoning_effort ? ` · ${run.reasoning_effort}` : ""}
                </div>
                <div class="cell-line muted num">{run.harness_version ?? "not claimed"}</div>
              </td>
              <td>
                <span class={["badge", statusClass(run)]}>
                  {run.status === "succeeded" && run.outcome ? decisionOutcomeLabel(run.outcome) : run.status}
                </span>
              </td>
              <td class="right num">{run.attempt_count}/{run.max_attempts}</td>
              <td class="num"><span class="cell-line">{fmtDateTime(run.finished_at)}</span></td>
              <td>
                {#if run.result}
                  <span class="cell-line muted">
                    {run.result.kind === "allocation" ? "Allocation" : "Signal"} #{run.result.id}
                  </span>
                {/if}
                {#if run.report || run.error}
                  <button
                    class="report-toggle"
                    type="button"
                    aria-expanded={reportOpen}
                    aria-controls={`run-report-${run.id}`}
                    onclick={() => toggleRunReport(run.id)}
                  >
                    <span aria-hidden="true">{reportOpen ? "▾" : "▸"}</span>
                    {run.error ? "Details" : "Report"}
                  </button>
                {:else if !run.result}
                  <span class="muted">—</span>
                {/if}
              </td>
              <td>
                <div class="row-actions">
                  {#if run.status === "queued" || run.status === "running"}
                    <button
                      class="btn small danger"
                      type="button"
                      onclick={() => requestRunAction(run, "cancel")}
                      disabled={busyAction === `cancel-${run.id}`}
                    >
                      Cancel
                    </button>
                  {:else if run.status === "failed"}
                    <button
                      class="btn small"
                      type="button"
                      onclick={() => retryRun(run)}
                      disabled={busyAction === `retry-${run.id}` ||
                        !settingsDraft?.enabled ||
                        retryBlocked(run)}
                    >
                      Retry
                    </button>
                  {/if}
                  <button
                    class="btn small danger"
                    type="button"
                    onclick={() => requestRunAction(run, "delete")}
                    disabled={Boolean(busyAction)}
                    aria-label={`Delete evaluation #${run.id} for ${run.portfolio.name}`}
                  >
                    Delete
                  </button>
                </div>
              </td>
            </tr>
            {#if (run.report || run.error) && reportOpen}
              <tr class="run-report-row">
                <td id={`run-report-${run.id}`} colspan="8" aria-live="off">
                  <div class="run-report-panel">
                    <div class="run-report-head">
                      <strong class="run-report-title" id={`run-report-title-${run.id}`}>
                        {run.error && run.report
                          ? "Evaluation details"
                          : run.error
                            ? "Error details"
                            : "Evaluation report"} for {run.portfolio.name} · run #{run.id}
                      </strong>
                      <button class="btn small" type="button" onclick={() => toggleRunReport(run.id)}>
                        Close
                      </button>
                    </div>
                    {#if run.error}
                      {#if run.report}<strong id={`run-error-label-${run.id}`}>Error details</strong>{/if}
                      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                      <pre
                        class="error-report"
                        tabindex="0"
                        role="region"
                        aria-labelledby={run.report
                          ? `run-error-label-${run.id}`
                          : `run-report-title-${run.id}`}>{run.error}</pre>
                    {/if}
                    {#if run.report}
                      {#if run.error}<strong id={`run-report-label-${run.id}`}>Evaluation report</strong>{/if}
                      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                      <pre
                        tabindex="0"
                        role="region"
                        aria-labelledby={run.error
                          ? `run-report-label-${run.id}`
                          : `run-report-title-${run.id}`}>{run.report}</pre>
                    {/if}
                  </div>
                </td>
              </tr>
            {/if}
          {:else}
            {#if !loading}
              <tr><td colspan="8" class="table-empty">No evaluation runs match these filters.</td></tr>
            {/if}
          {/each}
          {#if loading && runs.length === 0}
            <tr><td colspan="8" class="table-empty">Loading evaluation runs…</td></tr>
          {/if}
        </tbody>
      </table>
    </div>

    {#if nextCursor}
      <div class="more">
        <button class="btn" type="button" onclick={() => loadRuns(false)} disabled={loading}>
          {loading ? "Loading…" : "Load more"}
        </button>
      </div>
    {/if}
  </section>
</div>

{#if actionTarget}
  <ConfirmDialog
    bind:open={actionDialogOpen}
    title={runAction === "delete" ? "Delete evaluation?" : "Cancel evaluation?"}
    description={runAction === "delete"
      ? `Run #${actionTarget.id} for ${actionTarget.portfolio.name}, its report and its allocation or signal will be permanently removed. Performance will be recalculated from the remaining history. Any running worker will stop.`
      : `Run #${actionTarget.id} for ${actionTarget.portfolio.name} will receive a cancellation request. A running worker may need a moment to stop.`}
    confirmLabel={runAction === "delete" ? "Delete evaluation" : "Cancel evaluation"}
    busy={Boolean(busyAction)}
    {error}
    onConfirm={confirmRunAction}
  />
{/if}

<style>
  .automation-stack {
    display: grid;
    gap: 20px;
  }

  .automation-stack > .card {
    min-width: 0;
  }

  .config-head,
  .runtime-actions,
  .config-actions,
  .row-actions {
    display: flex;
    align-items: start;
    justify-content: space-between;
    gap: 12px;
  }

  .panel-head {
    margin-bottom: 18px;
  }

  .runtime-grid {
    display: grid;
    grid-template-columns: repeat(5, minmax(120px, 1fr));
    gap: 1px;
    margin-bottom: 18px;
    background: var(--border-subtle);
  }

  .runtime-heading {
    margin: 0 0 10px;
    font-size: 15px;
  }

  .runtime-grid > div {
    min-height: 82px;
    padding: 13px;
    background: var(--bg-surface);
  }

  .runtime-label,
  .field-label {
    display: block;
    margin-bottom: 5px;
    color: var(--text-secondary);
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }

  .runtime-actions {
    align-items: center;
    justify-content: space-between;
    padding-top: 16px;
  }

  .runtime-error {
    margin-bottom: 16px;
  }

  .settings-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(140px, 1fr));
    gap: 14px;
  }

  .field {
    margin-bottom: 14px;
  }

  .portfolio-configs {
    display: grid;
    gap: 14px;
  }

  .portfolio-config {
    background: var(--bg-surface);
  }

  .config-head {
    padding: 14px;
    margin-bottom: 0;
    align-items: center;
    background: var(--bg-inset);
  }

  .config-title {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 7px;
  }

  .liquidation-note {
    padding: 10px 14px;
    margin: 0;
    color: var(--neg);
    background: color-mix(in srgb, var(--neg) 7%, transparent);
    font-size: 12.5px;
  }

  .liquidation-note.contextual {
    color: var(--text-secondary);
    background: var(--bg-inset);
  }

  .config-fields {
    display: grid;
    grid-template-columns: minmax(240px, 1fr) minmax(320px, 1.4fr);
    gap: 16px;
    padding: 14px;
  }

  .weekday-group {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .weekday {
    min-width: 52px;
    min-height: 42px;
    padding: 8px 10px;
    border: 1px solid var(--border-strong);
    background: var(--bg-surface);
    font-size: 12px;
    font-weight: 650;
  }

  .weekday.selected {
    color: var(--accent-ink);
    border-color: var(--accent-ink);
    background: var(--accent-bg);
  }

  .cadence {
    margin-top: 6px;
    font-size: 12px;
  }

  .config-actions {
    justify-content: flex-end;
    padding: 0 14px 14px;
  }

  .filters {
    display: grid;
    grid-template-columns: repeat(2, minmax(180px, 280px));
    gap: 12px;
    margin-bottom: 16px;
  }

  .runs-table {
    min-width: 1134px;
    table-layout: fixed;
  }

  .runs-table .run-column {
    width: 102px;
  }

  .runs-table .portfolio-column {
    width: 190px;
  }

  .runs-table .model-column {
    width: 170px;
  }

  .runs-table .status-column {
    width: 170px;
  }

  .runs-table .attempts-column {
    width: 86px;
  }

  .runs-table .finished-column {
    width: 180px;
  }

  .runs-table .actions-column {
    width: 86px;
  }

  .runs-table td {
    vertical-align: top;
  }

  .cell-line {
    display: block;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .report-toggle {
    min-height: 32px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    color: var(--accent-ink);
    font-size: 12px;
  }

  pre {
    width: 100%;
    max-height: min(60vh, 560px);
    overflow: auto;
    padding: 14px;
    margin: 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    background: var(--bg-inset);
    font-family: var(--font-mono);
    font-size: 12px;
    line-height: 1.6;
  }

  .run-report-row > td {
    padding: 14px;
    background: var(--bg-raised);
  }

  .runs-table .run-report-row:hover > td {
    background: var(--bg-raised);
  }

  .run-report-head {
    min-width: 0;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    margin-bottom: 10px;
  }

  .run-report-panel {
    min-width: 0;
    width: 100%;
  }

  .run-report-title {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  pre.error-report {
    color: var(--neg);
  }

  .row-actions {
    flex-direction: column;
    align-items: stretch;
    justify-content: flex-start;
    gap: 6px;
  }

  .more {
    display: flex;
    justify-content: center;
    margin-top: 14px;
  }

  .portfolio-pagination {
    flex-direction: column;
    align-items: center;
    gap: 10px;
  }

  @media (max-width: 900px) {
    .settings-grid {
      grid-template-columns: repeat(2, minmax(140px, 1fr));
    }

    .runtime-grid {
      grid-template-columns: repeat(3, minmax(120px, 1fr));
    }

    .config-fields {
      grid-template-columns: 1fr;
    }
  }

  @media (max-width: 640px) {
    .settings-grid,
    .filters {
      grid-template-columns: 1fr;
    }

    .runtime-grid {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .panel-head,
    .config-head,
    .runtime-actions {
      align-items: stretch;
      flex-direction: column;
    }

    .panel-head > .btn,
    .runtime-actions > .btn {
      width: 100%;
      min-height: 44px;
    }

    .config-actions {
      display: grid;
      grid-template-columns: 1fr 1fr;
    }

    .config-actions .btn,
    .row-actions .btn {
      min-height: 40px;
    }

    .weekday-group {
      display: grid;
      grid-template-columns: repeat(5, minmax(0, 1fr));
    }

    .weekday {
      min-width: 0;
      padding-inline: 4px;
    }

    .run-report-row > td {
      padding: 0;
    }

    .run-report-panel {
      position: sticky;
      left: 0;
      width: calc(100vw - 56px);
      padding: 14px;
    }
  }

  @media (max-width: 420px) {
    .runtime-grid {
      grid-template-columns: 1fr;
    }

    .config-actions {
      grid-template-columns: 1fr;
    }
  }
</style>
