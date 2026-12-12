# Calidad de búsqueda: mapping v2, evaluación y dashboard

## Estado validado el 11/12/2026

El alias `online-retail-products` apunta al snapshot v2
`online-retail-products-v2-94985c896cd64007912ccb660810166e`, con 3.360 productos.
El índice v1 `online-retail-products-v1-8c60e155e7bf471a8d25a2e5ad87c6df` se conserva.
No se modificaron las transacciones ni sus categorías. El dashboard principal fue
reemplazado por calidad de búsqueda; el de ventas se conserva como
`online-retail-sales-archive`, además de un export con referencias en `local/dashboard-backups/`.

## Mapping y contrato

`opensearch/online-retail-products-v2.json` mantiene mapping estricto y añade:

| Campo | Origen y uso |
| --- | --- |
| `title` | Última descripción válida por fecha e ID de fila; búsqueda principal |
| `title.literal` | Misma cadena con analyzer standard; conserva términos literales |
| `title.raw` | Keyword para agrupaciones exactas |
| `description_variants` | Descripciones válidas observadas en los meses; pueden ser nombres históricos |
| `description_variant_count` | Cantidad de variantes distintas |
| `colors` | Tokens de color reconocidos en el título, no un atributo comercial certificado |
| `colors_source` | Regla de extracción `title_tokens_v1` |
| `catalog_source` | `historical_sales_projection` |
| `product_id.folded` | Código normalizado para encontrar variantes de mayúsculas |

Se conservan descripción, países observados, fechas y número de líneas de venta.
No se inventan marca, stock, precio vigente o categoría comercial.

El analyzer `catalog_text` aplica tokenizer standard, lowercase, asciifolding y
stemmer `minimal_english`: `CAFÉ Cups bowls bags` produce `cafe cup bowl bag`.
El primer intento con `light_english` no resolvió bowls/bags en este motor; la
evaluación bloqueó la promoción. Ese snapshot fallido sigue conservado, sin alias.

`multi_match` usa `best_fields` y AND, con pesos `title^4`, `title.literal^2`,
`description_variants^2` y `colors.text`. Los términos deben coincidir en un campo;
no se pretende un AND repartido entre todos los campos. Código exacto tiene boost
20; código normalizado, 10. Se mantiene una búsqueda secundaria sobre description
para compatibilidad con v1 durante rollback. País y código como filtros conservan
semántica exacta. La búsqueda no añade fuzziness ni sinónimos sin evaluación.

Referencias: [multi_match](https://docs.opensearch.org/3.10/query-dsl/full-text/multi-match/)
y [stemmer](https://docs.opensearch.org/3.10/analyzers/token-filters/stemmer/).

## Evaluación: alcance y resultados

`evaluation/queries.json` contiene 13 casos: 11 con uno o más productos esperados
verificados contra sus descripciones, y dos controles negativos. Son juicios
iniciales propuestos por el desarrollador, pendientes de revisión por Fernando.
No representan tráfico real ni un conjunto completo de documentos relevantes.
No se calcula precisión/recall global porque no existe etiquetado exhaustivo.

| Métrica | Baseline v1 | Candidate v2 |
| --- | ---: | ---: |
| Casos aprobados, incluidos negativos | 9/13 | 13/13 |
| MRR@10, sólo los 11 casos con objetivo | 0,636 | 0,955 |
| Consultas con objetivo sin resultados | 4/11 | 0/11 |

MRR promedia el inverso de la posición del primer resultado esperado (0 si no
aparece entre los primeros 10). Los controles negativos se excluyen de MRR y de
la fracción de vacíos; se aprueban si el total es cero. Los casos con objetivo se
aprueban si al menos un ID esperado aparece en top 10. No exige posición 1.

**Tradeoff visible:** para `85123a`, el índice contiene también ese ID exacto,
distinto de `85123A`. La nueva consulta prioriza el código escrito: el esperado
`85123A` pasa de posición 1 a 2. Se preservó el juicio original y se informa RR=0,5;
no se fusionaron IDs ni se alteraron etiquetas para mejorar el score.

Ejecución presentada: `20261211T200355Z-22f63783`. Los resultados de cada ejecución
se guardan en `search-quality-evaluations-v1` y los reportes locales se ignoran en
Git. El dashboard fija el run_id: no mezcla ejecuciones antiguas y nuevas.
Los tiempos son muestras de la evaluación, no percentiles ni prueba de capacidad.

## Reproducir

```bash
# Pruebas contra el OpenSearch local; cada integración limpia sólo su índice de test.
OPENSEARCH_TEST_URL=http://127.0.0.1:19200 .venv/bin/python -m pytest -q

# Rebuild desde muestras ya validadas; comparar antes de cambiar el alias.
.venv/bin/python -m scripts.index_products --data-dir /ruta/a/data/online-retail --evaluate

# Reemplazar la pantalla con el reporte emitido por el comando anterior.
.venv/bin/python -m scripts.search_quality_dashboard local/search-evaluation-RUN_ID.json

# Después del commit, construir imagen y desplegar API modificada.
./scripts/deploy_api.sh
```

La comparación usa query v1 congelada sobre el snapshot previo y query actual
sobre el candidato. Si el previo ya es v2, no es una comparación de mapping v1
contra v2; para repetir exactamente esta comparación usar nombres explícitos:

```bash
.venv/bin/python -m scripts.evaluate_search \
  --baseline online-retail-products-v1-8c60e155e7bf471a8d25a2e5ad87c6df \
  --candidate online-retail-products-v2-94985c896cd64007912ccb660810166e \
  --store > local/search-evaluation-repeat.json
```

Para volver al índice anterior, primero verificar `GET /_alias/online-retail-products`
y su conteo. Cambiar el alias con una sola operación `_aliases` que quite sólo el
snapshot v2 actual y añada el v1 conservado. No borrar índices. El código de la
API mantiene compatibilidad con documentos v1; los campos nuevos quedan vacíos.
Para volver al dashboard anterior, abrir el archivo conservado o importar el
export correspondiente con sus referencias desde Saved Objects.

## Leer la pantalla

Abrir [Calidad de búsqueda](http://127.0.0.1:15601/app/dashboards#/view/online-retail-weekly-sales-category).
Ver primero MRR y casos aprobados, después comparar las filas `plural-bags`,
`plural-bowls` y `accent`. Revisar `sku-case` para entender el tradeoff.
El selector temporal no filtra estos resultados: el patrón de evaluación no
usa campo de tiempo; la pantalla fija la ejecución. El buscador superior filtra
los resultados de evaluación almacenados, no lanza consultas al catálogo.
Usar [Swagger](http://127.0.0.1:18000/docs) para búsquedas nuevas.

Próximo paso acordado: logs y observabilidad, en una etapa posterior. El dashboard
actual mide calidad offline; no se presenta como monitoreo de tráfico real.


Verificación de entrega: 84 pruebas pasan (incluida integración real), pantalla
inspeccionada en navegador y los 13 casos repetidos por HTTP sobre el Service de
Kubernetes con igualdad de IDs y orden respecto al candidato. Readiness y Swagger
responden 200. Imagen desplegada: `3d56981c2dba950c0a8911e770d05069d588a202`.
Los conteos conservan 3.360 productos y 203.422 transacciones.

## Portada orientada a decisiones — 12/12/2026

La portada ahora responde qué mejoró y qué falta: 4 consultas mejoraron, 1
retrocedió en ranking y 8 quedaron iguales. Hay 11/11 consultas con producto
esperado encontrado entre los primeros 10 (antes 7/11). No se presenta el 13/13
de controles aprobados como si todos los resultados fueran primeros o relevantes.

La comparación reúne antes y después en una tabla, resuelve los nombres de
productos desde los snapshots evaluados y muestra los códigos junto al retroceso
`85123a`. Los enlaces de cada consulta permiten repetirla en la API actual;
la tabla sigue siendo una foto de la evaluación guardada. Las métricas MRR y
los tiempos se conservan en el dashboard `search-quality-technical`, enlazado
desde la portada. Las tarjetas narrativas no responden a filtros globales; esto
se indica en su sección de alcance.

La instalación conserva exports fechados antes de modificar objetos y usa
`scripts/search_quality_story.py` para interpretar la comparación. Requiere
port-forwards de administración de OpenSearch (19200) y Dashboards (15601),
además de los snapshots del reporte. No cambia el analyzer, la API, el ranking
ni los datos de productos. Verificación: recuento 4/1/8, identificación del
retroceso aunque `passed=1`, nombres resueltos y revisión visual de la portada.
