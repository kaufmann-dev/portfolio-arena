<script lang="ts">
  import { Check, Copy } from "@lucide/svelte";

  interface Props {
    value: string;
    label: string;
  }

  let { value, label }: Props = $props();
  let input = $state<HTMLInputElement>();
  let status = $state<"idle" | "copied" | "manual">("idle");
  let resetTimer: ReturnType<typeof setTimeout> | undefined;

  async function copy() {
    clearTimeout(resetTimer);
    try {
      await navigator.clipboard.writeText(value);
      status = "copied";
    } catch {
      input?.select();
      status = "manual";
    }
    resetTimer = setTimeout(() => (status = "idle"), 2500);
  }
</script>

<div class="copy-field">
  <input
    bind:this={input}
    aria-label={label}
    readonly
    spellcheck="false"
    {value}
    onfocus={(event) => event.currentTarget.select()}
  />
  <button class="btn small" type="button" aria-label={`Copy ${label}`} onclick={copy}>
    {#if status === "copied"}
      <Check size={14} aria-hidden="true" /> Copied
    {:else}
      <Copy size={14} aria-hidden="true" /> Copy
    {/if}
  </button>
  <span class="visually-hidden" aria-live="polite">
    {#if status === "copied"}
      {label} copied.
    {:else if status === "manual"}
      Copying was blocked. The text is selected; press Ctrl+C or ⌘C.
    {/if}
  </span>
</div>

<style>
  .copy-field {
    display: flex;
    gap: 8px;
    min-width: 0;
  }

  input {
    flex: 1;
    min-width: 0;
    font-family: var(--font-mono);
    font-size: 12.5px;
    text-overflow: clip;
  }

  button {
    flex: none;
  }
</style>
