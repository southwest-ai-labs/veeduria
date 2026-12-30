# Operación de VeedurIA · SECOP II

## Cada día a las 06:17 de Bogotá

El flujo SECOP II diario arranca en GitHub Actions a las 11:17 UTC, con inicio sujeto a cola. También admite ejecución manual. El responsable de operación revisa ambas etapas y el artefacto secop-aggregates. Para reproducir el lote localmente ejecute `python scripts/daily.py`. Mantenga un único escritor por directorio.

1. **Validación.** Probar el extractor con entradas sintéticas y respuestas vacías, probar el servidor local y ejecutar Rust con el lockfile. Detener la extracción si falla una prueba.
2. **Extracción.** Consultar por separado los contratos firmados y procesos publicados. Registrar los tamaños recibidos y las horas UTC. Una página reciente por origen permite vigilancia exploratoria. No permite estimar el mercado nacional.
3. **Ordenamiento.** Deduplicar por identificador de contrato o proceso dentro del lote, ordenar procesos por plazo ascendente con faltantes al final y conservar COP y prefijos UNSPSC. Comparar rawContracts con contracts y rawProcesses con tenders. Investigar cualquier diferencia antes de comparar períodos.
4. **Análisis.** Conciliar contratos por entidad, calcular percentiles de montos positivos y revisar los tamaños por grupo. Revisar los excluidos en analysis.json. Benford compara primeros dígitos con la distribución teórica. Con menos de 110 montos válidos se omite el contraste. Incluso por encima de ese mínimo, comprobar diversidad de escalas y sesgo de selección antes de interpretar el resultado. Una desviación no prueba fraude.
5. **Control de salida.** Exigir tres conjuntos útiles y conteos conciliados. Guardar copia local en data/datalake/history/fecha/hora UTC. El manifiesto se reemplaza al final. Verificar los SHA-256 antes de consumir los archivos si hubo una interrupción. En GitHub se conservan solo el manifiesto y el análisis agregado durante 30 días. El último paso comprueba la compilación del sitio.

## Incidentes

Si falta un lote por más de 26 horas, el operador revisa Actions, cuota, conectividad y esquema de cada fuente. Conserve el último lote válido con su fecha visible. Reintente manualmente tras corregir la causa y contraste conteos y huellas. Si se interrumpió la copia, restaure los cinco archivos de una misma carpeta de historial. No sustituya ausencias con datos de ejemplo. El umbral es un procedimiento manual.

## Siguientes entregas y criterios de salida

| Plazo | Responsable | Trabajo y prueba de aceptación |
| --- | --- | --- |
| Primeros 7 días | Operación | Revisar a diario ambos jobs y registrar retrasos, descartes y exclusiones. Confirmar siete lotes consecutivos y ensayar una recuperación. |
| Semana 2 | Datos | Implementar paginación por fecha e ID, solapamiento de 48 horas y actualización por ID. Repetir un intervalo sin duplicar contratos y recuperar una corrección tardía. |
| Semana 3 | Datos | Separar originales restringidos de tablas públicas minimizadas. Particionar Parquet por fuente y fecha UTC, contrastar conteos y totales COP contra JSON. Excluir texto libre y revisar datos personales antes de compartir. |
| Semana 4 | Analítica | Validar nombres de entidades frente a identificadores estables. Segmentar por modalidad y UNSPSC. Omitir comparaciones de grupos pequeños y contrastar una muestra con SECOP. |
| Tras la revisión | Operación | Probar un destino de ensayo con permisos mínimos, verificar los tres JSON por descarga y cambiar el puntero solo tras verificar el lote. Coordinar la desactivación del publicador antiguo para evitar doble escritura. |

Este flujo no modifica el datalake compartido, las credenciales ni los Workers de producción. La historia local requiere almacenamiento persistente y no sobrevive a un runner efímero.
