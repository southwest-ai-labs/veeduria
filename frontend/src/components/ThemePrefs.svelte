<script>
  import { onMount } from 'svelte'

  let theme = $state('light')
  let alpha = $state('0.05')
  let copFormat = $state('full')
  let drawerOpen = $state(false)

  function applyTheme(next) {
    theme = next
    document.documentElement.setAttribute('data-theme', next)
    try {
      localStorage.setItem('veeduria:theme', next)
    } catch {}
  }

  function broadcastPrefs() {
    try {
      localStorage.setItem('veeduria:alpha', alpha)
      localStorage.setItem('veeduria:copFormat', copFormat)
    } catch {}
    window.dispatchEvent(new CustomEvent('veeduria:prefs', {
      detail: { theme, alpha: Number(alpha), copFormat }
    }))
  }

  function setAlpha(next) {
    alpha = next
    broadcastPrefs()
  }

  function setCopFormat(next) {
    copFormat = next
    broadcastPrefs()
  }

  onMount(() => {
    const current = document.documentElement.getAttribute('data-theme')
    if (current === 'dark' || current === 'light') theme = current
    try {
      const savedAlpha = localStorage.getItem('veeduria:alpha')
      if (savedAlpha === '0.01' || savedAlpha === '0.05') alpha = savedAlpha
      const savedCop = localStorage.getItem('veeduria:copFormat')
      if (savedCop === 'full' || savedCop === 'compact') copFormat = savedCop
    } catch {}
    broadcastPrefs()
  })
</script>

<div class="prefs-wrap">
  <button
    type="button"
    class="btn btn-icon"
    onclick={() => applyTheme(theme === 'dark' ? 'light' : 'dark')}
    aria-label={theme === 'dark' ? 'Cambiar a modo claro Papel de Archivo' : 'Cambiar a modo oscuro Cartografía Abisal'}
    title={theme === 'dark' ? 'Modo claro (Papel de Archivo)' : 'Modo oscuro (Cartografía Abisal)'}
  >
    <span class="material-symbols-outlined" aria-hidden="true">
      {theme === 'dark' ? 'light_mode' : 'dark_mode'}
    </span>
  </button>

  <button
    type="button"
    class="btn btn-icon"
    onclick={() => (drawerOpen = !drawerOpen)}
    aria-expanded={drawerOpen}
    aria-controls="prefs-panel"
    aria-label="Preferencias forenses y de visualización"
    title="Preferencias de visualización"
  >
    <span class="material-symbols-outlined" aria-hidden="true">tune</span>
  </button>

  {#if drawerOpen}
    <div id="prefs-panel" class="prefs-popover" role="dialog" aria-label="Preferencias del observatorio">
      <div class="prefs-head">
        <strong class="title-md">Preferencias de Telemetría</strong>
        <button type="button" class="btn btn-ghost" style="padding:4px;" onclick={() => (drawerOpen = false)} aria-label="Cerrar preferencias">
          <span class="material-symbols-outlined" aria-hidden="true">close</span>
        </button>
      </div>

      <div class="prefs-group">
        <span class="label-sm">Polaridad visual</span>
        <div class="prefs-row">
          <button type="button" class="chip" aria-pressed={theme === 'light'} onclick={() => applyTheme('light')}>Claro</button>
          <button type="button" class="chip" aria-pressed={theme === 'dark'} onclick={() => applyTheme('dark')}>Oscuro</button>
        </div>
      </div>

      <div class="prefs-group">
        <span class="label-sm">Nivel de significancia (Benford)</span>
        <div class="prefs-row">
          <button type="button" class="chip mono-sm" aria-pressed={alpha === '0.01'} onclick={() => setAlpha('0.01')}>α = 0.01</button>
          <button type="button" class="chip mono-sm" aria-pressed={alpha === '0.05'} onclick={() => setAlpha('0.05')}>α = 0.05</button>
        </div>
      </div>

      <div class="prefs-group">
        <span class="label-sm">Formato de montos (COP)</span>
        <div class="prefs-row">
          <button type="button" class="chip" aria-pressed={copFormat === 'full'} onclick={() => setCopFormat('full')}>COP completo</button>
          <button type="button" class="chip" aria-pressed={copFormat === 'compact'} onclick={() => setCopFormat('compact')}>COP abreviado</button>
        </div>
      </div>
    </div>
  {/if}
</div>

<style>
  .prefs-wrap {
    position: relative;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .prefs-popover {
    position: absolute;
    top: calc(100% + 10px);
    right: 0;
    width: 272px;
    padding: 16px;
    border-radius: var(--radius-card);
    background: var(--surface-lowest);
    border: 1px solid var(--outline-variant);
    box-shadow: 0 12px 32px rgba(15, 23, 42, 0.14);
    z-index: 60;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .prefs-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--outline-variant);
  }
  .prefs-group {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .prefs-row {
    display: flex;
    gap: 8px;
  }
  .prefs-row .chip {
    flex: 1;
    justify-content: center;
  }
</style>
