<script>
  import { onMount } from 'svelte'

  let { rows = [], secopBase = '' } = $props()

  let query = $state('')
  let filter = $state('all')
  let sortBy = $state('deadline')
  let limit = $state(12)
  let copFormat = $state('full')
  let copiedId = $state(null)

  const normalize = (text) => String(text ?? '').toLowerCase().normalize('NFD').replace(/\p{M}/gu, '')

  function formatCop(amount) {
    if (amount === null || !Number.isFinite(amount)) return 'Sin monto positivo'
    if (copFormat === 'compact') {
      if (amount >= 1e9) return `COP $${(amount / 1e9).toFixed(2)} MM`
      if (amount >= 1e6) return `COP $${(amount / 1e6).toFixed(1)} M`
    }
    return 'COP $' + new Intl.NumberFormat('es-CO', { maximumFractionDigits: 0 }).format(amount)
  }

  let counts = $derived({
    all: rows.length,
    published: rows.filter(r => r.status === 'Publicado').length,
    direct: rows.filter(r => r.isDirect).length,
    short: rows.filter(r => r.isShortDeadline).length,
    priced: rows.filter(r => r.amount !== null).length
  })

  let filtered = $derived.by(() => {
    const terms = normalize(query.trim()).split(/\s+/).filter(Boolean)
    const list = rows.filter(row => {
      if (filter === 'published' && row.status !== 'Publicado') return false
      if (filter === 'direct' && !row.isDirect) return false
      if (filter === 'short' && !row.isShortDeadline) return false
      if (filter === 'priced' && row.amount === null) return false
      if (terms.length === 0) return true
      const haystack = normalize([row.id, row.mode, row.region, row.status, ...row.codes].join(' '))
      return terms.every(t => haystack.includes(t))
    })

    if (sortBy === 'amount_desc') {
      return [...list].sort((a, b) => (b.amount ?? -1) - (a.amount ?? -1))
    }
    if (sortBy === 'region') {
      return [...list].sort((a, b) => a.region.localeCompare(b.region, 'es'))
    }
    return list
  })

  async function copyCitation(row) {
    const sourceLink = secopBase ? `${secopBase}${encodeURIComponent(row.id)}` : row.id
    const cite = `VeedurIA (SECOP II p6dx-8zbt) · Proceso ${row.id} · ${row.mode} · ${row.region} · ${formatCop(row.amount)} · Plazo: ${row.deadline ?? 'sin informar'} · ${sourceLink}`
    try {
      await navigator.clipboard.writeText(cite)
      copiedId = row.id
      setTimeout(() => {
        if (copiedId === row.id) copiedId = null
      }, 1800)
    } catch {}
  }

  onMount(() => {
    try {
      const saved = localStorage.getItem('veeduria:copFormat')
      if (saved === 'full' || saved === 'compact') copFormat = saved
    } catch {}
    const handler = (e) => {
      if (e.detail?.copFormat) copFormat = e.detail.copFormat
    }
    window.addEventListener('veeduria:prefs', handler)
    return () => window.removeEventListener('veeduria:prefs', handler)
  })
</script>

<div class="wall-controls">
  <div class="search-row">
    <div class="search-input-wrap">
      <span class="material-symbols-outlined search-icon" aria-hidden="true">search</span>
      <input
        id="telemetry-search"
        type="search"
        class="input search-input"
        bind:value={query}
        oninput={() => (limit = 12)}
        placeholder="Buscar por código CO1.REQ, modalidad, departamento o UNSPSC..."
        aria-label="Buscar procesos en el muro de observación"
      />
    </div>
    <select class="input sort-select" bind:value={sortBy} aria-label="Ordenar procesos">
      <option value="deadline">Orden: Plazo más próximo</option>
      <option value="amount_desc">Orden: Mayor presupuesto COP</option>
      <option value="region">Orden: Departamento (A–Z)</option>
    </select>
  </div>

  <div class="chip-row" role="group" aria-label="Filtros rápidos de procesos">
    <button type="button" class="chip" aria-pressed={filter === 'all'} onclick={() => { filter = 'all'; limit = 12 }}>
      Todos ({counts.all})
    </button>
    <button type="button" class="chip" aria-pressed={filter === 'published'} onclick={() => { filter = 'published'; limit = 12 }}>
      Publicados ({counts.published})
    </button>
    <button type="button" class="chip" aria-pressed={filter === 'direct'} onclick={() => { filter = 'direct'; limit = 12 }}>
      Contratación directa ({counts.direct})
    </button>
    <button type="button" class="chip" aria-pressed={filter === 'short'} onclick={() => { filter = 'short'; limit = 12 }}>
      Plazo &lt; 5 días ({counts.short})
    </button>
    <button type="button" class="chip" aria-pressed={filter === 'priced'} onclick={() => { filter = 'priced'; limit = 12 }}>
      Con presupuesto ({counts.priced})
    </button>
  </div>

  <p class="mono-sm" role="status" style="margin:0; color:var(--outline);">
    Mostrando {Math.min(limit, filtered.length)} de {filtered.length} procesos coincidentes ({rows.length} en la muestra SECOP II).
  </p>
</div>

<div class="wall-grid">
  {#each filtered.slice(0, limit) as row (row.id)}
    <article class="card feed-row-enter">
      <div class="card-band">
        <div class="chip-row">
          <span class={`badge ${row.status === 'Publicado' ? 'badge-teal' : 'badge-neutral'}`}>
            {row.status}
          </span>
          {#if row.isShortDeadline}
            <span class="badge badge-amber">Plazo corto ({row.daysToDeadline}d)</span>
          {/if}
          {#if row.isDirect}
            <span class="badge badge-primary">Modalidad directa</span>
          {/if}
        </div>
        <span class="mono-sm" style="color:var(--on-surface-variant);">{row.id}</span>
      </div>

      <div class="card-body process-body">
        <div>
          <h3 class="title-md">{row.mode}</h3>
          <p class="body-md" style="margin:4px 0 0;">
            <strong>{row.region}</strong>
            {#if row.codes.length}
              · <span class="mono-sm">UNSPSC {row.codes.slice(0, 3).join(', ')}</span>
            {/if}
          </p>
        </div>

        <div class="process-metrics">
          <div>
            <span class="label-sm" style="color:var(--outline);">Presupuesto base</span>
            <div class="mono-md" style="font-weight:700; color:var(--on-surface);">{formatCop(row.amount)}</div>
          </div>
          <div>
            <span class="label-sm" style="color:var(--outline);">Fecha límite</span>
            <div class="mono-sm" style="color:var(--on-surface-variant);">{row.deadline ?? 'Sin informar'}</div>
          </div>
        </div>

        <div class="process-actions">
          <button type="button" class="btn btn-secondary btn-sm" onclick={() => copyCitation(row)}>
            <span class="material-symbols-outlined" style="font-size:16px;" aria-hidden="true">
              {copiedId === row.id ? 'check' : 'content_copy'}
            </span>
            <span>{copiedId === row.id ? 'Cita copiada' : 'Copiar cita'}</span>
          </button>
          {#if secopBase}
            <a
              class="btn btn-ghost btn-sm"
              href={`${secopBase}${encodeURIComponent(row.id)}`}
              target="_blank"
              rel="noopener noreferrer"
            >
              Fuente SECOP II ↗
            </a>
          {/if}
        </div>
      </div>
    </article>
  {:else}
    <div class="callout" style="grid-column: 1 / -1;">
      <span class="material-symbols-outlined" aria-hidden="true">info</span>
      <span>No se encontraron procesos con ese criterio. Prueba limpiar los filtros o reducir las palabras clave.</span>
    </div>
  {/each}
</div>

{#if filtered.length > limit}
  <div style="display:flex; justify-content:center; margin-top:24px;">
    <button type="button" class="btn btn-secondary" onclick={() => (limit += 12)}>
      Mostrar más procesos ({filtered.length - limit} restantes)
    </button>
  </div>
{/if}

<style>
  .wall-controls {
    display: flex;
    flex-direction: column;
    gap: 14px;
    margin-bottom: 20px;
  }
  .search-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 240px;
    gap: 12px;
  }
  .search-input-wrap {
    position: relative;
  }
  .search-icon {
    position: absolute;
    left: 12px;
    top: 50%;
    transform: translateY(-50%);
    color: var(--outline);
    pointer-events: none;
  }
  .search-input {
    padding-left: 40px;
  }
  .wall-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
  }
  .process-body {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .process-metrics {
    display: grid;
    grid-template-columns: 1.3fr 1fr;
    gap: 12px;
    padding: 12px;
    border-radius: var(--radius-md);
    background: var(--surface-container);
  }
  .process-actions {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .btn-sm {
    padding: 6px 10px;
    font-size: 0.8rem;
  }
  @media (max-width: 768px) {
    .search-row,
    .wall-grid {
      grid-template-columns: 1fr;
    }
  }
</style>
