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
