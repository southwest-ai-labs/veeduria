<script>
  import Badge from '@swal/ui/components/Badge.svelte'
  let { rows } = $props()
  let query = $state('')
  let limit = $state(10)
  const normalize = text => text.toLowerCase().normalize('NFD').replace(/\p{M}/gu, '')
  const money = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 2 })
  let terms = $derived(normalize(query.trim()).split(/\s+/))
  let results = $derived(rows.filter(row => {
    const text = normalize([row.id, row.mode, row.region, row.status, ...row.codes].join(' '))
    return terms.every(word => text.includes(word))
  }))
</script>

<h2><label for="search">Buscar licitaciones y otros procesos</label></h2>
<input id="search" type="search" bind:value={query} oninput={() => limit = 10}
  placeholder="Código, modalidad, departamento o UNSPSC" />
<p role="status">{results.length} de {rows.length} procesos</p>
{#each results.slice(0, limit) as row}
  <article>
    <div>
      <Badge variant={row.status === 'Publicado' ? 'success' : 'neutral'}>{row.status}</Badge>
      <h3>{row.mode}</h3>
      {row.region} · {row.id}
      {#if row.codes.length}<p>UNSPSC {row.codes.join(', ')}</p>{/if}
    </div>
    <div>
      <strong>{row.amount === null ? 'Sin monto positivo' : '$ ' + money.format(row.amount) + ' COP'}</strong>
      <p>Plazo {row.deadline ?? 'sin informar'}</p>
      <a href={'https://www.datos.gov.co/resource/p6dx-8zbt.json?id_del_proceso=' + row.id}
        aria-label={'Ver registro de ' + row.id + ' en Datos Abiertos (JSON)'}>Fuente SECOP II ↗</a>
    </div>
  </article>
{:else}
  <p>{rows.length ? 'Sin coincidencias. Prueba con menos palabras.' : 'La muestra no contiene procesos consultables.'}</p>
{/each}
{#if results.length > limit}
  <button onclick={() => limit += 10}>Mostrar más procesos</button>
{/if}
