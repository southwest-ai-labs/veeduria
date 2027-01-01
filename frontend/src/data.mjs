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
    return {
      digit: idx + 1,
      observed: obs,
      expected: Number(expected.toFixed(1)),
      observedPct: Number(observedPct.toFixed(1)),
      expectedPct: Number(expectedPct.toFixed(1))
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
    .slice(0, 8)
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

export async function loadSample() {
  const [processes, risk, prices, analysisRaw, longitudinalRaw] = await Promise.all([
    read('tenders_latest', 'p6dx-8zbt'),
    read('entity_risk_summary', 'jbjy-vk9h'),
    read('price_benchmarks', 'jbjy-vk9h'),
    readOptional('analysis'),
    readOptional('longitudinal_analytics')
  ])
  const rows = processes.tenders.filter(t => typeof t.ocid === 'string' && /^CO1\.REQ\.\d+$/.test(t.ocid))
    .map(t => ({
      id: t.ocid,
      mode: modes.has(t.modality) ? t.modality : 'Otra modalidad',
      region: regions.has(t.rawMeta?.departamento) ? t.rawMeta.departamento : 'Sin departamento',
      status: statuses.has(t.rawMeta?.estado) ? t.rawMeta.estado : 'Sin estado',
      amount: t.currency === 'COP' && Number.isFinite(t.budgetAmount) && t.budgetAmount > 0 ? t.budgetAmount : null,
      deadline: /^\d{4}-\d\d-\d\d$/.test(t.deadlineAt) ? t.deadlineAt : null,
      codes: (t.classificationCodes ?? []).filter(c => typeof c === 'string' && /^\d{8}$/.test(c))
    }))
  const entities = Object.values(risk.entities)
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
    .slice(0, 8)

  return {
    rows,
    dates: [processes, risk, prices].map(d => new Date(d.generatedAt)),
    metrics: [
      ['Procesos consultables', rows.length],
      ['Entidades contratantes', entities.length],
      ['Contratos analizados', entities.reduce((n, e) => n + e.contractCount, 0)],
      ['Grupos de montos', Object.keys(prices.benchmarks).length]
    ],
    benford: formatBenford(analysisRaw),
    longitudinal: formatLongitudinal(longitudinalRaw),
    topBenchmarks
  }
}
