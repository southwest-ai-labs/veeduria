<script>
  let { label = 'CLI', code = '' } = $props()
  let copied = $state(false)

  async function copyCode() {
    try {
      await navigator.clipboard.writeText(code)
      copied = true
      setTimeout(() => (copied = false), 1800)
    } catch {}
  }
</script>

<div class="code-block">
  <div class="code-block-header">
    <span>{label}</span>
    <button type="button" class="copy-btn" onclick={copyCode}>
      <span class="material-symbols-outlined" style="font-size:15px;" aria-hidden="true">
        {copied ? 'check' : 'content_copy'}
      </span>
      <span>{copied ? 'Copiado' : 'Copiar'}</span>
    </button>
  </div>
  <pre><code>{code}</code></pre>
</div>

<style>
  .copy-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 10px;
    border-radius: 6px;
    border: 1px solid #334155;
    background: #1E293B;
    color: #E2E8F0;
    font-family: var(--font-body);
    font-size: 0.75rem;
    font-weight: 600;
    cursor: pointer;
  }
  .copy-btn:hover {
    background: #334155;
  }
</style>
