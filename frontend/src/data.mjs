import { readFile } from 'node:fs/promises'
import { resolve } from 'node:path'

async function read(name, source) {
  const path = resolve('../data/datalake', name + '.json')
  const data = JSON.parse(await readFile(path, 'utf8'))
  if (data.source !== 'SECOP_II:' + source || !Number.isFinite(Date.parse(data.generatedAt))) {
    throw new Error('Origen o fecha inválidos en ' + name)
  }
  return data
}

async function readOptional(name) {
  try {
    const path = resolve('../data/datalake', name + '.json')
    return JSON.parse(await readFile(path, 'utf8'))
  } catch {
    return null
  }
}

// Los campos de texto libres pueden identificar a personas. Solo publicar categorías conocidas.
const regions = new Set([
  'Amazonas', 'Antioquia', 'Arauca', 'Atlántico', 'Distrito Capital de Bogotá', 'Bolívar',
  'Boyacá', 'Caldas', 'Caquetá', 'Casanare', 'Cauca', 'Cesar', 'Chocó', 'Córdoba',
  'Cundinamarca', 'Guainía', 'Guaviare', 'Huila', 'La Guajira', 'Magdalena', 'Meta',
  'Nariño', 'Norte de Santander', 'Putumayo', 'Quindío', 'Risaralda', 'Santander',
  'San Andrés, Providencia y Santa Catalina', 'Sucre', 'Tolima', 'Valle del Cauca', 'Vaupés', 'Vichada'
])
const modes = new Set([
  'Mínima cuantía', 'Contratación régimen especial', 'Selección abreviada subasta inversa',
  'Contratación directa', 'Contratación Directa (con ofertas)', 'Licitación pública Obra Publica',
  'Licitación pública', 'Solicitud de información a los Proveedores', 'Subasta de prueba',
  'Contratación régimen especial (con ofertas)', 'Concurso de méritos abierto',
  'Selección abreviada de menor cuantía'
])
const statuses = new Set(['Cancelado', 'Publicado', 'Borrador', 'En aprobación', 'Aprobado', 'Cerrado'])

function formatBenford(raw) {
  if (!raw || !Array.isArray(raw.observed) || !Array.isArray(raw.expected) || raw.observed.length !== 9) {
    return null
  }
  const sampleSize = Number(raw.sample_size) || 0
  const excluded = Number(raw.excluded) || 0
  const digits = raw.observed.map((obs, idx) => {
    const expected = Number(raw.expected[idx]) || 0
    const observedPct = sampleSize > 0 ? (obs / sampleSize) * 100 : 0
    const expectedPct = sampleSize > 0 ? (expected / sampleSize) * 100 : 0
    const diffPct = Number((observedPct - expectedPct).toFixed(1))
    return {
      digit: idx + 1,
      observed: obs,
      expected: Number(expected.toFixed(1)),
      observedPct: Number(observedPct.toFixed(1)),
      expectedPct: Number(expectedPct.toFixed(1)),
      diffPct,
      isNotable: Math.abs(diffPct) >= 3.0
    }
  })
  return {
    sampleSize,
    excluded,
    chiSquare: typeof raw.chi_square === 'number' ? Number(raw.chi_square.toFixed(2)) : null,
    pValue: typeof raw.p_value === 'number' ? Number(raw.p_value.toFixed(4)) : null,
    minSample: 110,
    digits
  }
}

function formatLongitudinal(raw) {
  if (!raw || typeof raw !== 'object') return null
  const ev = raw.entityValidation ?? {}
  const seg = raw.segmentation ?? {}
  const segments = Object.values(seg.comparableSegments ?? {})
    .sort((a, b) => (b.sampleSize ?? 0) - (a.sampleSize ?? 0))
    .slice(0, 12)
  return {
    generatedAt: typeof raw.generatedAt === 'string' ? raw.generatedAt : null,
    stableIdCoverage: typeof ev.stableIdCoverage === 'number' ? Math.round(ev.stableIdCoverage * 100) : 0,
    uniqueEntities: Number(ev.uniqueEntities) || 0,
    nameDriftCount: Number(ev.nameDriftCount) || 0,
    nameCollisionCount: Number(ev.nameCollisionCount) || 0,
    minGroupSize: Number(seg.minGroupSize) || 15,
    comparableSegmentCount: Number(seg.comparableSegmentCount) || 0,
    omittedSmallGroupCount: Number(seg.omittedSmallGroupCount) || 0,
    segments
  }
}

function buildTerritories(rows) {
  const map = new Map()
  for (const row of rows) {
    const key = row.region
    const cur = map.get(key) ?? {
      region: key,
      total: 0,
      published: 0,
      withAmount: 0,
      withDeadline: 0,
      shortDeadline: 0,
      directMode: 0,
      totalBudget: 0
    }
    cur.total += 1
    if (row.status === 'Publicado') cur.published += 1
    if (row.amount !== null) {
      cur.withAmount += 1
      cur.totalBudget += row.amount
    }
    if (row.deadline !== null) cur.withDeadline += 1
    if (row.isShortDeadline) cur.shortDeadline += 1
    if (row.mode.toLowerCase().includes('directa')) cur.directMode += 1
    map.set(key, cur)
  }

  return [...map.values()]
    .map(t => {
      const completenessPct = t.total > 0
        ? Math.round(((t.withAmount + t.withDeadline) / (t.total * 2)) * 100)
        : 0
      const shortPct = t.total > 0 ? Math.round((t.shortDeadline / t.total) * 100) : 0
      let integrityStatus = 'Verificado'
      if (completenessPct < 60 || shortPct >= 40) {
        integrityStatus = 'Alerta'
      } else if (completenessPct < 85 || shortPct >= 20) {
        integrityStatus = 'Observación'
      }
      return { ...t, completenessPct, shortPct, integrityStatus }
    })
    .sort((a, b) => b.total - a.total || b.totalBudget - a.totalBudget)
}

export async function loadSample() {
  const [processes, risk, prices, analysisRaw, longitudinalRaw, manifestRaw] = await Promise.all([
    read('tenders_latest', 'p6dx-8zbt'),
    read('entity_risk_summary', 'jbjy-vk9h'),
    read('price_benchmarks', 'jbjy-vk9h'),
    readOptional('analysis'),
    readOptional('longitudinal_analytics'),
    readOptional('manifest')
  ])

  const refTime = Date.parse(processes.generatedAt)
  const rows = processes.tenders
    .filter(t => typeof t.ocid === 'string' && /^CO1\.REQ\.\d+$/.test(t.ocid))
    .map(t => {
      const deadline = /^\d{4}-\d\d-\d\d$/.test(t.deadlineAt) ? t.deadlineAt : null
      let daysToDeadline = null
      if (deadline) {
        const diffMs = Date.parse(deadline + 'T23:59:59Z') - refTime
        daysToDeadline = Math.ceil(diffMs / 86400000)
      }
      const mode = modes.has(t.modality) ? t.modality : 'Otra modalidad'
      return {
        id: t.ocid,
        mode,
        region: regions.has(t.rawMeta?.departamento) ? t.rawMeta.departamento : 'Sin departamento',
        status: statuses.has(t.rawMeta?.estado) ? t.rawMeta.estado : 'Sin estado',
        amount: t.currency === 'COP' && Number.isFinite(t.budgetAmount) && t.budgetAmount > 0 ? t.budgetAmount : null,
        deadline,
        daysToDeadline,
        isShortDeadline: daysToDeadline !== null && daysToDeadline >= 0 && daysToDeadline <= 5,
        isDirect: mode.toLowerCase().includes('directa'),
        codes: (t.classificationCodes ?? []).filter(c => typeof c === 'string' && /^\d{8}$/.test(c))
      }
    })

  const entities = Object.entries(risk.entities ?? {})
    .map(([slug, e]) => ({
      slug,
      entityName: String(e.entityName ?? slug).replace(/\s+/g, ' ').trim(),
      contractCount: Number(e.contractCount) || 0,
      totalValue: Number(e.totalValue) || 0,
      avgRiskScore: Number(e.avgRiskScore) || 0,
      maxRiskLevel: String(e.maxRiskLevel ?? 'Bajo'),
      directContractingRatio: Number(e.directContractingRatio) || 0,
      highRiskCount: Number(e.highRiskCount) || 0
    }))
    .sort((a, b) => b.avgRiskScore - a.avgRiskScore || b.totalValue - a.totalValue)

  const topByVolume = [...entities]
    .sort((a, b) => b.totalValue - a.totalValue || b.contractCount - a.contractCount)
    .slice(0, 15)

  const topBenchmarks = Object.entries(prices.benchmarks ?? {})
    .filter(([key, val]) => /^unspsc:\d{4,6}$/.test(key) && val && Number(val.sampleCount) >= 2)
    .map(([key, val]) => ({
      bucket: key,
      sampleCount: Number(val.sampleCount) || 0,
      p25Amount: Number(val.p25Amount) || 0,
      medianAmount: Number(val.medianAmount) || 0,
      p75Amount: Number(val.p75Amount) || 0
    }))
    .sort((a, b) => b.sampleCount - a.sampleCount || b.medianAmount - a.medianAmount)
    .slice(0, 16)

  const territories = buildTerritories(rows)
  const totalContracts = entities.reduce((n, e) => n + e.contractCount, 0)
  const totalContractValue = entities.reduce((n, e) => n + e.totalValue, 0)
  const totalTenderBudget = rows.reduce((n, r) => n + (r.amount ?? 0), 0)
  const shortDeadlineCount = rows.filter(r => r.isShortDeadline).length
  const withAmountCount = rows.filter(r => r.amount !== null).length
  const withDeadlineCount = rows.filter(r => r.deadline !== null).length
  const completenessPct = rows.length > 0
    ? Math.round(((withAmountCount + withDeadlineCount) / (rows.length * 2)) * 100)
    : 0
  const directEntitiesCount = entities.filter(e => e.directContractingRatio >= 0.8).length
  const elevatedRiskEntities = entities.filter(e => e.avgRiskScore >= 50 || e.highRiskCount > 0)

  return {
    rows,
    entities,
    topByVolume,
    territories,
    dates: [processes, risk, prices].map(d => new Date(d.generatedAt)),
    metrics: [
      ['Procesos consultables', rows.length],
      ['Entidades contratantes', entities.length],
      ['Contratos analizados', totalContracts],
      ['Grupos UNSPSC', Object.keys(prices.benchmarks ?? {}).length]
    ],
    summary: {
      totalContracts,
      totalContractValue,
      totalTenderBudget,
      shortDeadlineCount,
      withAmountCount,
      withDeadlineCount,
      completenessPct,
      directEntitiesCount,
      elevatedRiskCount: elevatedRiskEntities.length,
      regionsCovered: territories.filter(t => t.region !== 'Sin departamento').length
    },
    benford: formatBenford(analysisRaw),
    longitudinal: formatLongitudinal(longitudinalRaw),
    topBenchmarks,
    manifest: manifestRaw
  }
}
