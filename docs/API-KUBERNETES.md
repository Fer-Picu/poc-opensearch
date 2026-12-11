# API en Kubernetes: ejecutar, entender y crecer

## Recorrido de una búsqueda

```mermaid
flowchart LR
    U[Swagger o curl en el host] -->|port-forward 18000 a 8000| S[Service search-api]
    subgraph K[kind local / catalog-search]
      S --> P[Pod: contenedor FastAPI]
      D[Deployment: mantiene una réplica] -.-> P
      C[ConfigMap: OPENSEARCH_URL] -.-> P
      P -->|HTTP interno opensearch:9200| O[Service OpenSearch]
      O --> E[OpenSearch StatefulSet]
      E --> V[PVC: índices persistentes]
    end
```

La imagen contiene Python, las dependencias de consulta y `search_api`. Un
contenedor es una ejecución de esa imagen; dentro corre Uvicorn en el puerto
8000. El Pod aloja ese contenedor. El Deployment conserva la cantidad de réplicas
solicitada y gestiona reemplazos. El Service identifica los Pods disponibles;
la API encuentra OpenSearch por DNS interno. El port-forward es un túnel local
para acceder al laboratorio; la API no lo usa para consultar OpenSearch.

La API no tiene datos persistentes propios. El índice de productos y el de
transacciones viven en OpenSearch. Su PVC sobrevive a reemplazos del Pod; este
almacenamiento local se pierde si se elimina el cluster kind.

## Construir y desplegar

Desde la raíz del repositorio, con cambios confirmados en Git:

```bash
./scripts/deploy_api.sh
```

El script etiqueta la imagen con el commit completo, la carga en kind, aplica
ConfigMap/Service/Deployment y espera el rollout. Usa siempre el contexto
`kind-poc-opensearch` y namespace `catalog-search`. No recrea infraestructura ni
carga datasets. `imagePullPolicy: Never` requiere cargar la imagen local antes;
es una decisión de este laboratorio, no la política para un registry AWS.

Abrir un túnel en otra terminal, si no hay uno activo en ese puerto:

```bash
kubectl --context kind-poc-opensearch -n catalog-search port-forward --address 127.0.0.1 service/search-api 18000:8000
```

Abrir http://127.0.0.1:18000/docs y ejecutar `GET /products` con `q=tea`.

```bash
curl -fsS http://127.0.0.1:18000/version
curl -fsS 'http://127.0.0.1:18000/products?q=tea&limit=3'
kubectl --context kind-poc-opensearch -n catalog-search get pods,svc
kubectl --context kind-poc-opensearch -n catalog-search logs deployment/search-api --tail=20
```

`/version` identifica el commit de la imagen. Los logs registran plantilla de ruta,
status y duración HTTP; no registran consultas completas ni códigos de producto.
`took_ms` mide el trabajo reportado por OpenSearch; no incluye todo el viaje HTTP.
Las dependencias están fijadas en `requirements-api.lock`; la imagen base usa
`python:3.13-slim`, una etiqueta mutable. Para reproducir exactamente también la
base, fijar su digest en una iteración posterior.

## Diagnóstico y recuperación

Antes de cada ejercicio, predecir qué debería cambiar. Ejecutar uno por vez.

**Reemplazo de proceso.** Eliminar únicamente un Pod de `search-api` usando su
nombre exacto, obtenido con `get pods -l app=search-api`. El Deployment crea otro.
El índice no cambia. Un port-forward ligado al Pod anterior puede finalizar:
volver a abrirlo después del reemplazo.

**Dependencia inaccesible sin tocar OpenSearch.** La siguiente configuración
apunta a un puerto cerrado del propio Pod. La nueva réplica debe seguir viva,
pero no estar Ready. El rollout conserva la réplica anterior disponible.

```bash
kubectl --context kind-poc-opensearch -n catalog-search set env deployment/search-api OPENSEARCH_URL=http://127.0.0.1:1
kubectl --context kind-poc-opensearch -n catalog-search get pods -l app=search-api
kubectl --context kind-poc-opensearch -n catalog-search describe deployment/search-api
kubectl --context kind-poc-opensearch -n catalog-search logs deployment/search-api --all-pods=true --tail=20
kubectl --context kind-poc-opensearch -n catalog-search get events --sort-by=.lastTimestamp
```

Liveness consulta `/health/live`; readiness consulta el alias de productos.
Para verificar ambos en la réplica fallida, usar su nombre exacto:

```bash
kubectl --context kind-poc-opensearch -n catalog-search exec POD_FALLIDO -- python -c 'import httpx; print([(p, httpx.get("http://127.0.0.1:8000"+p).status_code) for p in ["/health/live", "/health/ready"]])'
```

Esperado: 200 y 503, sin reinicios continuos. Restaurar inmediatamente:

```bash
kubectl --context kind-poc-opensearch -n catalog-search rollout undo deployment/search-api
kubectl --context kind-poc-opensearch -n catalog-search rollout status deployment/search-api --timeout=180s
```

El undo restaura la plantilla del Deployment, no una ConfigMap editada por fuera.
Para cambiar ConfigMap, reaplicar la configuración correcta y ejecutar un
`rollout restart deployment/search-api`: las variables se leen al iniciar el Pod.
Para una versión de imagen defectuosa se puede usar el mismo rollback, siempre
que la revisión y la imagen anterior sigan disponibles en el nodo.

## Cómo se traslada este aprendizaje a AWS

Esto es una propuesta de evolución; no hay recursos AWS desplegados.

| Responsabilidad | Laboratorio actual | Posible destino AWS |
| --- | --- | --- |
| Guardar la imagen | Docker local y carga con kind | ECR, registro de imágenes |
| Orquestar la API | Deployment y Service en kind | EKS si querés conservar Kubernetes |
| Ejecutar contenedores | Nodo kind dentro de Docker | Capacidad EC2 o Fargate según plataforma y requisitos |
| Alternativa de orquestación | Kubernetes | ECS, con definición de tarea y servicio propios |
| Motor de búsqueda | OpenSearch con PVC local | Amazon OpenSearch Service privado, tras validar compatibilidad |
| Objetos del dataset | Moto, emulación S3 | S3 con permisos y persistencia reales |

ECR guarda imágenes, EKS ofrece Kubernetes y ECS es otra opción de orquestación.
Fargate proporciona cómputo sin administrar servidores; no reemplaza el registro
ni es sinónimo de Kubernetes. Fuentes: [servicios de contenedores AWS](https://aws.amazon.com/containers/)
y [Fargate FAQ](https://aws.amazon.com/fargate/faqs/).

Para aprender Kubernetes, el camino coherente es entender este Deployment y luego
evaluar EKS. Para alojar una API sin necesitar Kubernetes, evaluar ECS con Fargate.
No hace falta implementar ambas alternativas. En ambos casos faltaría diseñar
red privada, identidad y permisos, TLS, entrada de tráfico, secretos cuando sean
necesarios, monitoreo, backups y costos. La API actual no firma peticiones SigV4:
un destino con autorización IAM necesitaría adaptar el cliente; cambiar sólo la
URL no completa esa migración. También se debe comprobar la versión soportada
del motor y el mapping. Ver [OpenSearch Service](https://docs.aws.amazon.com/opensearch-service/latest/developerguide/what-is.html)
y [dominios en VPC](https://docs.aws.amazon.com/opensearch-service/latest/developerguide/vpc.html).

El siguiente crecimiento funcional puede ser un worker de indexación separado:
API para lecturas, cola para eventos y worker para escrituras. Se escala cada
proceso por su propia carga. Primero resolver duplicados, orden y reintentos;
no agregar una cola sólo para sumar un servicio. Esta etapa sigue pendiente.

## Recorrido práctico con las métricas del dashboard

Revisión viva del 11/12/2026: el dashboard `Online Retail — evolución semanal`
contiene un panel de suma de `line_amount_gbp`, agrupada por semana y
`product_category`, filtrando `line_type: sale`. Guarda el rango enero–junio de
2011. No contiene métricas operativas de FastAPI.

1. Abrir [Swagger](http://127.0.0.1:18000/docs), ejecutar `/products` con `q=tea`
   y `limit=3`. `total=52` cuenta productos que coinciden; no ventas ni facturas.
2. Observar el log de esa ruta:
   `kubectl --context kind-poc-opensearch -n catalog-search logs deployment/search-api --since=2m | grep 'route=/products '`.
   El status y `duration_ms` describen la operación de la API.
3. Abrir [el dashboard](http://127.0.0.1:15601/app/dashboards#/view/online-retail-weekly-sales-category).
   Mantener enero–junio de 2011. Su consulta va desde Dashboards a OpenSearch,
   sin pasar por FastAPI. No esperar que una búsqueda en Swagger aumente ventas.

Valores comprobados por agregación directa en ese período:

| Clasificación de línea | Cantidad de líneas | Suma de importes GBP |
| --- | ---: | ---: |
| sale | 197.408 | 3.868.017,820 |
| cancellation | 3.766 | -353.726,610 |
| adjustment | 2.248 | 134.702,531 |
| Total | 203.422 | 3.648.993,741 |

Son importes históricos del dataset, no ingresos cobrados ni beneficio.
Las cancelaciones cuentan líneas, no pedidos completos cancelados. El panel
actual muestra sólo `sale`; por eso no debe reconciliarse con la suma de las tres
clasificaciones sin aplicar el mismo filtro.

**Problema confirmado:** 1.623 líneas `sale` cuya descripción contiene COFFEE
figuran como categoría `fees`, por la coincidencia de FEE dentro de COFFEE en
`scripts/ingest_retail.py`. Por ejemplo, KENSINGTON COFFEE SET. El total monetario
no cambia, pero el desglose por categorías no es fiable hasta corregir y migrar
los datos de forma controlada. Esta revisión no alteró índices ni paneles.

**Muestra operativa puntual:** la búsqueda devolvió HTTP 200, 52 coincidencias y
3 elementos; cliente 65,5 ms, middleware FastAPI 15,6 ms y OpenSearch `took_ms=6`.
La duración del cliente incluye transporte y port-forward; el middleware mide
hasta obtener la respuesta de la aplicación, no toda la entrega al cliente.
No se puede obtener un percentil p95, tasa de errores o capacidad a partir de
esta única petición. Los logs existen, pero no se están recolectando en un
backend de métricas ni visualizando en el dashboard actual.
