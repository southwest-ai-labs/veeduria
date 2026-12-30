# VeedurIA | Contratación pública en Colombia

Este núcleo permite revisar una muestra reciente de SECOP II sin cuentas ni servicios de pago. Incluye un extractor Python y una biblioteca Rust independiente. La aplicación web y los servicios de producción quedan fuera de esta primera entrega.

## Reproducir el análisis

Desde la raíz, con Python 3.11 o superior y Rust estable, ejecute las pruebas sin consultar SECOP.

```sh
python scripts/test_extract_secop_datalake.py
cargo test --locked --manifest-path backend/Cargo.toml
```

Para consultar los datos públicos ejecute `python scripts/extract-secop-to-datalake.py`. El extractor usa la biblioteca estándar. Puede configurar `SOCRATA_APP_TOKEN` en el entorno. Nunca lo incluya en archivos versionados.

## Datos y límites

El extractor consulta una página de [contratos](https://www.datos.gov.co/resource/jbjy-vk9h.json) por fecha de firma y otra de [procesos](https://www.datos.gov.co/resource/p6dx-8zbt.json) por fecha de publicación, en orden descendente. Los límites predeterminados son 200 y 120. Ajuste `SECOP_CONTRACTS_LIMIT` y `SECOP_TENDERS_LIMIT` entre 10 y 1000. La muestra cambia con el tiempo y carece de representatividad histórica.

Los archivos se generan en `data/datalake/` o en `DATALAKE_OUTPUT_DIR`.

| Archivo | Interpretación |
| --- | --- |
| tenders_latest.json | Procesos con identificador y título. Un plazo vacío requiere consultar la fuente. |
| entity_risk_summary.json | Indicadores de contratos agrupados por nombre normalizado de entidad. Pueden existir homónimos. |
| price_benchmarks.json | Distribución de montos contractuales positivos en COP por prefijo UNSPSC o sector. Son valores totales, sin ajuste por cantidad ni duración. |

La puntuación Python parte de 15 y suma 20 si el monto supera mil millones de COP, 35 por modalidad directa y 25 por menciones de urgencia o emergencia en el objeto. Los niveles cambian al superar 30, 50 y 75 puntos. La matriz Rust implementa reglas independientes y se prueba por separado. Estas señales orientan una revisión documental. Por sí solas no demuestran irregularidades.

Los resultados se guardan localmente. Revise los textos libres y los enlaces de origen antes de redistribuir datos. Para reportar errores, incluya un ejemplo sintético y el resultado esperado. Evite compartir credenciales o datos personales.

## Procedencia

Adaptación del trabajo de SouthWest AI Labs y colaboradores de VeedurIA, incluidos beri y Brahyan Belalcazar. Se conserva el texto de licencia recibido. Su encabezado identifica otro producto y requiere aclaración antes de abrir el repositorio.
