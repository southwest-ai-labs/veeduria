<script>
  import { onMount } from 'svelte'

  let { benford } = $props()
  let alpha = $state(0.05)
  let selectedDigit = $state(null)

  const maxPct = 36

  let isStatisticallySignificant = $derived(
    benford && benford.pValue !== null && benford.sampleSize >= benford.minSample && benford.pValue < alpha
  )

  let activeRow = $derived(
    benford?.digits?.find(d => d.digit === selectedDigit) ?? null
  )

  onMount(() => {
    try {
      const saved = localStorage.getItem('veeduria:alpha')
      if (saved === '0.01' || saved === '0.05') alpha = Number(saved)
    } catch {}
    const handler = (e) => {
      if (e.detail?.alpha) alpha = Number(e.detail.alpha)
    }
    window.addEventListener('veeduria:prefs', handler)
    return () => window.removeEventListener('veeduria:prefs', handler)
  })
</script>

{#if benford}
  <div class="card">
    <div class="card-band">
      <div class="chip-row">
        <span class="badge badge-primary mono-sm">Motor Rust · analysis.json</span>
        {#if benford.sampleSize < benford.minSample}
          <span class="badge badge-amber">Muestra &lt; {benford.minSample} (contraste omitido)</span>
        {:else if isStatisticallySignificant}
          <span class="badge badge-rose">Desviación significativa (p &lt; {alpha})</span>
        {:else}
          <span class="badge badge-teal">Compatible con Benford (p ≥ {alpha})</span>
        {/if}
      </div>
      <span class="mono-sm" style="color:var(--on-surface-variant);">
        n = {benford.sampleSize} · χ² = {benford.chiSquare ?? 'N/A'} · p = {benford.pValue ?? 'N/A'} · α = {alpha}
      </span>
    </div>

    <div class="card-body">
      <div class="legend-row">
        <span><i class="swatch obs"></i> Observado SECOP II (%)</span>
        <span><i class="swatch notable"></i> Desviación ≥ 3.0 pp</span>
        <span><i class="swatch exp"></i> Curva teórica de Benford (%)</span>
      </div>

      <div class="chart-wrap">
        <svg viewBox="0 0 720 280" role="img" aria-label="Gráfico de barras de Ley de Benford: observado vs esperado para dígitos 1 a 9" class="benford-svg">
          {#each [0, 10, 20, 30] as tick}
            {@const y = 240 - (tick / maxPct) * 210}
            <line x1="48" y1={y} x2="700" y2={y} stroke="var(--outline-variant)" stroke-dasharray="3 3" stroke-width="1" />
            <text x="40" y={y + 4} text-anchor="end" fill="var(--outline)" font-family="var(--font-mono)" font-size="11">{tick}%</text>
          {/each}

          {#each benford.digits as d, idx}
            {@const xCenter = 88 + idx * 72}
            {@const barH = Math.min(210, (d.observedPct / maxPct) * 210)}
            {@const barY = 240 - barH}
            {@const fill = d.isNotable ? 'var(--error)' : 'var(--primary)'}
            <g
              class="bar-group"
              role="button"
              tabindex="0"
              aria-label={`Dígito ${d.digit}: observado ${d.observedPct}%, esperado ${d.expectedPct}%`}
              onmouseenter={() => (selectedDigit = d.digit)}
              onfocus={() => (selectedDigit = d.digit)}
              onclick={() => (selectedDigit = d.digit)}
            >
              <rect
                x={xCenter - 20}
                y={barY}
                width="40"
                height={barH}
                rx="4"
                fill={fill}
                opacity={selectedDigit === null || selectedDigit === d.digit ? 0.9 : 0.45}
                class="benford-bar-anim"
              />
              <text x={xCenter} y={barY - 6} text-anchor="middle" fill="var(--on-surface)" font-family="var(--font-mono)" font-size="11" font-weight="600">
                {d.observedPct}%
              </text>
              <text x={xCenter} y="262" text-anchor="middle" fill="var(--on-surface-variant)" font-family="var(--font-mono)" font-size="12" font-weight="600">
                {d.digit}
              </text>
            </g>
          {/each}

          <polyline
            fill="none"
            stroke="var(--verified-teal)"
            stroke-width="2.5"
            points={benford.digits.map((d, idx) => `${88 + idx * 72},${240 - Math.min(210, (d.expectedPct / maxPct) * 210)}`).join(' ')}
          />
          {#each benford.digits as d, idx}
            <circle
              cx={88 + idx * 72}
              cy={240 - Math.min(210, (d.expectedPct / maxPct) * 210)}
              r="4.5"
              fill="var(--surface-lowest)"
              stroke="var(--verified-teal)"
              stroke-width="2.5"
            />
          {/each}
        </svg>
      </div>

      {#if activeRow}
        <div class="callout" style="margin-top:14px;">
          <span class="material-symbols-outlined" aria-hidden="true">analytics</span>
          <div>
            <strong>Dígito {activeRow.digit}:</strong>
            observado <span class="mono-sm">{activeRow.observed} contratos ({activeRow.observedPct}%)</span> frente a
            <span class="mono-sm">{activeRow.expected} esperados ({activeRow.expectedPct}%)</span> ·
            diferencia <span class="mono-sm">{activeRow.diffPct > 0 ? `+${activeRow.diffPct}` : activeRow.diffPct} pp</span>.
          </div>
        </div>
      {/if}

      <div class="table-wrap" style="margin-top:18px;">
        <table class="data-table">
          <thead>
            <tr>
              <th>Dígito</th>
              <th class="num">Observado (n)</th>
              <th class="num">Esperado (n)</th>
              <th class="num">Observado (%)</th>
              <th class="num">Benford (%)</th>
              <th class="num">Desviación (pp)</th>
            </tr>
          </thead>
          <tbody>
            {#each benford.digits as d}
              <tr>
                <td class="mono-md"><strong>Dígito {d.digit}</strong></td>
                <td class="num">{d.observed}</td>
                <td class="num">{d.expected}</td>
                <td class="num"><strong>{d.observedPct}%</strong></td>
                <td class="num">{d.expectedPct}%</td>
                <td class="num">
                  <span class={`badge ${d.isNotable ? 'badge-rose' : 'badge-neutral'} mono-sm`}>
                    {d.diffPct > 0 ? `+${d.diffPct}` : d.diffPct} pp
                  </span>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </div>
  </div>
{:else}
  <div class="callout callout-amber">
    <span class="material-symbols-outlined" aria-hidden="true">warning</span>
    <span>No se encontró <code>data/datalake/analysis.json</code> en esta compilación. Ejecuta <code>python scripts/daily.py</code> para generar el contraste Rust.</span>
  </div>
{/if}

<style>
  .legend-row {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    font-size: 0.82rem;
    color: var(--on-surface-variant);
    margin-bottom: 12px;
  }
  .legend-row span {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .swatch {
    display: inline-block;
    width: 12px;
    height: 12px;
    border-radius: 3px;
  }
  .swatch.obs { background: var(--primary); }
  .swatch.notable { background: var(--error); }
  .swatch.exp {
    background: var(--verified-teal);
    border-radius: 9999px;
  }
  .chart-wrap {
    width: 100%;
    overflow-x: auto;
  }
  .benford-svg {
    width: 100%;
    min-width: 520px;
    height: auto;
    display: block;
  }
  .bar-group {
    cursor: pointer;
    outline: none;
  }
</style>
