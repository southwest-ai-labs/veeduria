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

export async function loadSample() {
  const [processes, risk, prices] = await Promise.all([
    read('tenders_latest', 'p6dx-8zbt'),
    read('entity_risk_summary', 'jbjy-vk9h'),
    read('price_benchmarks', 'jbjy-vk9h')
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
  return {
    rows,
    dates: [processes, risk, prices].map(d => new Date(d.generatedAt)),
    metrics: [
      ['Procesos consultables', rows.length],
      ['Entidades contratantes', entities.length],
      ['Contratos analizados', entities.reduce((n, e) => n + e.contractCount, 0)],
      ['Grupos de montos', Object.keys(prices.benchmarks).length]
    ]
  }
}
