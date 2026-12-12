# Continuar la PoC: API de búsqueda dentro de Kubernetes

Documento de arranque para una conversación nueva. Preparado el 11/12/2026.
Base de código inspeccionada: `fa5ad2e` (`master`). Este documento es un plan;
no acredita que sus tareas pendientes estén implementadas.

## Objetivo acordado

Completar una API de búsqueda pequeña, comprobable y desplegada en Kubernetes
local. Fernando debe poder explicar el recorrido de una consulta, desplegar una
versión, diagnosticar una falla y recuperar el servicio.

El proyecto es una PoC personal de Search & Discovery inspirada en una JD de
Senior Software Engineer, Search Backend (ATG/Santex). La JD pide Python/FastAPI,
Elasticsearch/OpenSearch, indexación con RabbitMQ, Kubernetes, CI/CD y operación.
La PoC demuestra decisiones y experimentos locales; no acredita experiencia
productiva, alta disponibilidad ni escala de millones de documentos.

**El próximo paso después de este alcance es la etapa de eventos: RabbitMQ y
worker de indexación. Está pendiente y no se implementa en esta etapa.**

## Ubicación y límites

- Directorio: `/home/ferexo/Documents/ChatGPT/poc-opensearch`.
- Repositorio correcto: `https://github.com/Fer-Picu/poc-opensearch`.
- Contexto Kubernetes: `kind-poc-opensearch`.
- Cluster kind: `poc-opensearch`; namespace: `catalog-search`.
- Portfolio: `https://fer-picu.github.io/` y `/en.html`; no modificarlo en esta etapa.
- Usar ramas `codex/…` para el trabajo nuevo y preservar cambios ajenos.
- No publicar en otras cuentas. Verificar identidad y remoto antes de cualquier push.
- No guardar en Git datasets, credenciales, kubeconfig ni logs locales.
- No borrar ni recrear el cluster, el namespace, PVCs o índices existentes.
- Trabajar de a un hito: implementación, evidencia, explicación y ejercicio.
  No agregar componentes para completar una lista de tecnologías de la JD.

## Estado confirmado en el código

| Componente | Existe | Limitación |
|---|---|---|
| Ingesta Python | `scripts/ingest_retail.py`, validación y carga vía S3 emulado | Se ejecuta en el host |
| Transacciones | `online-retail-transactions-v1` | Datos históricos, no catálogo comercial actual |
| Proyección de productos | `scripts/index_products.py` | Snapshot batch desde archivos locales validados |
| Índices de productos | `online-retail-products-v1-<uuid>` | Los snapshots anteriores se conservan; no hay limpieza automática |
| Alias de consulta | `online-retail-products` | Cambio después de carga, refresh y verificación de cantidad |
| API | `search_api/main.py` | Se ejecuta con Uvicorn en el host; no tiene imagen ni Deployment |
| Búsqueda | Descripción con `match`, código exacto con boost, país y código como filtros | Analyzer `standard`; relevancia sin evaluación formal |
| Paginación | `offset` y `limit`, máximo 50 por página y ventana de 1000 | Sin PIT; puede variar entre páginas si cambia el índice |
| Salud | `/health/live`, `/health/ready` | Pendiente validar su uso real como probes |
| Infraestructura | `k8s/kind.yaml`, `k8s/local.yaml`, `k8s/s3.yaml` | Un nodo local, sin autenticación/TLS; no es alta disponibilidad |
| Pruebas | 34 pasaron el 11/12/2026 | Sólo dos prueban la construcción de consultas; faltan pruebas HTTP y del publicador |
| CI/CD | No hay workflow ni Dockerfile de la API | Pendiente |

Manifiestos actuales: OpenSearch 3.10.1 (StatefulSet + PVC de 5 GiB), Dashboards
3.10.0 y Moto 5.2.7 (Deployments). Kubernetes kind usa una imagen fijada por digest.
Revisar el estado vivo antes de afirmar que estos servicios están corriendo.

Resultados históricos verificados en la sesión: 203.422 líneas de transacciones
de enero–junio de 2011 y 3.360 productos. No asumir que siguen cargados: comprobar
conteos y alias. No publicar los archivos que contienen los registros.

Los productos incluyen código, descripción, países observados, primera/última
fecha y cantidad de líneas de venta. No incluyen stock ni precio vigente. La
descripción se selecciona por fecha y, ante empate diario, por ID de fila: el
desempate es reproducible, no una prueba de orden cronológico intradía.

## Problemas concretos que debe resolver este trabajo

1. La API usa `local_url()`, que admite sólo loopback. En Kubernetes debe poder
   consultar el Service `http://opensearch:9200` dentro del mismo namespace.
   Separar la configuración del servicio de las restricciones de los importadores;
   no relajar globalmente la protección de los scripts de ingesta.
2. La API importa `ALIAS` desde el indexador, y éste importa la ingesta y sus
   dependencias. Separar constantes/configuración compartida para no acoplar la
   imagen de consulta al procesamiento XLSX y S3.
3. Las pruebas actuales no cubren la API HTTP, fallas de OpenSearch ni garantías
   del cambio de alias. Un contador de tests no equivale a cobertura suficiente.
4. El README tiene afirmaciones antiguas (sin backend, sin índice de productos)
   y un diagrama que todavía no muestra la API. Actualizarlo al estado final.

## Arquitectura objetivo de esta etapa

```mermaid
flowchart LR
    user["Swagger / curl en el navegador o terminal"] -->|"port-forward, sólo loopback"| svc
    subgraph cluster["kind local · namespace catalog-search"]
        svc["Service search-api"] --> api["Pod FastAPI · Deployment"]
        api -->|"HTTP al nombre del Service"| osservice["Service opensearch"]
        osservice --> os["OpenSearch · StatefulSet + PVC"]
        dash["Dashboards"] --> osservice
        moto["Moto S3"]
    end
    files["Muestras validadas en el host"] --> builder["Indexador de productos en el host"]
    builder -->|"port-forward de administración"| osservice
```

La ingesta batch y el publicador de snapshots pueden seguir en el host. La API
debe consultar OpenSearch por red interna, sin depender del port-forward del host.
Dashboards consulta transacciones; la API consulta el alias de productos.

## Hito 1 — Contrato de búsqueda y CI

Implementar pruebas HTTP con un backend controlado: búsqueda exitosa, cero
resultados, filtros, paginación, entrada inválida, producto inexistente, timeout,
backend inaccesible y respuesta parcial. Comprobar liveness independientemente
de OpenSearch y readiness dependiente del índice de búsqueda.

Probar la proyección: un documento por producto, selección reproducible de
descripción, exclusión de cancelaciones/ajustes y muestras inválidas. Probar que
un fallo de bulk o de conteo impide el cambio de alias.

Agregar una integración pequeña con OpenSearch real y datos sintéticos: mapping,
analyzer, consulta textual, código exacto, filtros y alias. No descargar los seis
meses para cada ejecución de CI. Un test que crea y consulta un índice debe usar
un nombre exclusivo de prueba y limpiar sólo ese recurso.

Configurar GitHub Actions para ejecutar las comprobaciones en PR/push. El primer
objetivo es integración continua; no llamarlo despliegue continuo. Documentar
cómo reproducir los mismos checks localmente.

**Criterio de cierre:** una regresión deliberada falla por un motivo comprensible;
el código corregido pasa. Fernando puede explicar la diferencia entre test de
consulta, test HTTP y prueba contra OpenSearch real.

## Hito 2 — Empaquetar la API

Crear Dockerfile y `.dockerignore`, fijar dependencias y ejecutar sin root.
La imagen no debe contener muestras, `.git`, credenciales o archivos del host.
Ejecutar Uvicorn en `0.0.0.0` dentro del contenedor, con un puerto documentado.

Configurar `OPENSEARCH_URL` en el entorno del servicio, no desde un parámetro de
la petición del usuario. Definir defaults locales claros y validar la URL de
configuración. Mantener el destino de las consultas bajo control del operador.

**Criterio de cierre:** construir y arrancar la imagen, probar Swagger y la API,
identificar la versión ejecutada y explicar imagen, contenedor, proceso y puerto.

## Hito 3 — Desplegar la API en Kubernetes

Crear un manifiesto específico para la API: Deployment de una réplica, Service
ClusterIP, ConfigMap para configuración no secreta, requests/limits y probes.
No inventar un Secret si esta demo no requiere credenciales.

Cargar la imagen etiquetada en kind y configurar la política de pull apropiada.
Usar `http://opensearch:9200` como destino interno. El acceso desde el host será
un port-forward del Service de la API; no crear Ingress o exposición pública.

Probes: startup para tiempo de arranque, liveness para salud del proceso y
readiness para capacidad de atender consultas. Una caída de OpenSearch no debe
convertirse en un ciclo de reinicios de una API cuyo proceso está sano.

**Criterio de cierre:** búsqueda desde Swagger a través del Service, sin Uvicorn
en el host y sin port-forward de OpenSearch usado por la API. Verificar versión,
respuestas, configuración, logs y consumo antes de dar el despliegue por válido.

## Hito 4 — Operación comprensible y entrega reproducible

Documentar un recorrido corto: construir/obtener imagen, cargarla en kind,
desplegar, esperar rollout y probar búsqueda. Asociar la imagen al commit.
CI debe comprobar también que la imagen se construye. Publicarla en un registry
es opcional posterior; el despliegue local puede seguir siendo manual y repetible.

GitHub Actions alojado no tiene acceso automático al cluster local. No exponer
el cluster ni agregar un runner personal sólo para automatizar ese último paso.

Preparar ejercicios guiados y reversibles, con predicción antes de ejecutar:

- Reemplazar un Pod de la API y observar que el Deployment lo repone.
- Introducir una configuración incorrecta en la API y diagnosticarla con
  `get`, `describe`, `logs` y eventos; restaurar después la configuración.
- Distinguir liveness de readiness cuando la dependencia no está disponible.
- Desplegar una versión defectuosa de la API y recuperar la anterior.
- Explicar qué persiste en el PVC y qué se pierde al eliminar el cluster.

Agregar logs útiles sin consultas completas ni datos sensibles; documentar
status, tiempo de petición y errores. Distinguir latencia HTTP de `took_ms`, que
es tiempo reportado por OpenSearch. Métricas más amplias quedan para otra iteración.

**Criterio de cierre:** Fernando puede seguir una petición de punta a punta,
identificar la versión, encontrar una falla y recuperar la API con una guía breve.
Una única máquina y un único nodo siguen siendo un laboratorio, no HA.

## Método de aprendizaje y control

Por hito: explicar el problema, revisar un cambio pequeño, ejecutarlo, observar
evidencia y practicar una falla. Registrar qué quedó validado y qué sigue pendiente.
No avanzar automáticamente a eventos si todavía cuesta explicar el despliegue.

Preguntas de salida: ¿qué componente hace esto?, ¿por qué existe?, ¿cómo lo
compruebo?, ¿qué ocurre si falla?, ¿cómo vuelvo al estado anterior?

Usar commits pequeños y documentar comandos con contexto/namespace explícitos.
Evaluar memoria y CPU reales antes de agregar servicios; no prometer capacidad
basándose sólo en que los manifiestos fueron aceptados.

## Próxima etapa acordada: eventos

Después de cerrar API + Kubernetes, diseñar RabbitMQ y un worker. Empezar con
eventos sintéticos explícitos de actualización de producto; el dataset histórico
no provee un flujo de cambios real.

El diseño deberá resolver ID y versión de evento, duplicados, eventos fuera de
orden, confirmación después de indexar, reintentos limitados, cola de errores y
una medida de retraso de indexación. Definir cómo conviven los cambios con un
rebuild batch para que un snapshot antiguo no los borre. Implementar esto en una
etapa separada y con pruebas de fallos.

MySQL, Redis, Airflow, Go, búsqueda vectorial, frontend complejo y AWS real quedan
fuera del alcance inmediato. Incorporarlos sólo frente a un problema demostrado.
La mejora del dashboard y el bug heurístico FEE/COFFEE siguen pendientes separados;
la API de productos actual no usa esas categorías para buscar o filtrar.

## Arranque sugerido para el nuevo contexto

Leer este documento y luego el código relevante. Confirmar `git status`, commit,
remoto, dependencias, contexto Kubernetes, pods, alias y puertos antes de cambiar
algo. Los procesos locales y port-forwards de sesiones anteriores pueden no existir.

Empezar por el hito 1. No reconstruir el cluster ni volver a descargar datos si
los recursos existentes están sanos. Actualizar este documento con evidencias
al cerrar cada hito, sin convertir tareas pendientes en hechos confirmados.

## Evidencia de ejecución — hito 1, 11/12/2026

Implementado en la rama `codex/search-api-contract-ci`, en el worktree
`/home/ferexo/.codex/worktrees/72bd/poc-opensearch`. Se preservaron los cambios
previos del README y docs del directorio original.

**Confirmado localmente:** 67 pruebas pasan contra Python 3.13 y las dependencias
del entorno existente del proyecto. Incluyen contrato HTTP con transporte
controlado, proyección, garantías del publicador e integración sintética contra
OpenSearch del contexto `kind-poc-opensearch`. La integración usa un índice y un
alias UUID exclusivos; al finalizar no quedaron índices `test-search-*`.
El alias de productos siguió apuntando a
`online-retail-products-v1-8c60e155e7bf471a8d25a2e5ad87c6df`.
Conteos antes de las pruebas: 3.360 productos y 203.422 transacciones.

**Regresión detectada:** al sustituir `check_bulk` por una función que ignora
el resultado, sólo en memoria de un proceso de prueba, el caso `bulk` falla con
`DID NOT RAISE`. El publicador defectuoso aceptaría un bulk fallido. No se modificó
el código productivo para este experimento.

**CI preparado, pendiente de verificar en GitHub:** `.github/workflows/ci.yml`
ejecuta pruebas unitarias/HTTP y una integración con OpenSearch 3.10.1 aislado en
Docker. No se hizo push ni se ejecutó Actions. Es integración continua, no CD.
La construcción de imagen se agregará al implementar el hito 2.

**Limitación observada:** Starlette emite una advertencia de deprecación del uso
de httpx en TestClient. Las pruebas pasan con el lock actual; no se migraron
clientes ni dependencias dentro de este hito.

Comandos, capas de prueba y ejercicio: [HITO-1-VALIDACION.md](HITO-1-VALIDACION.md).
El cierre pedagógico requiere que Fernando ejecute el ejercicio y explique el
resultado. Los hitos 2–4 y eventos siguen pendientes; esta evidencia no acredita
una API desplegada en Kubernetes.


## Prioridad actual y despliegue validado — 11/12/2026

Fernando priorizó explícitamente API en Kubernetes y comprensión del crecimiento
hacia AWS; CI no bloquea esta entrega. Esta sección actualiza el estado histórico
del hito 1 descrito arriba.

Confirmado: imagen construida desde `5d227483cc53bfc79e0c9bc89b9adfa5d7b739a7`,
cargada en kind y Deployment disponible en `catalog-search`. Proceso con UID 10001,
filesystem de sólo lectura, dependencias de API separadas de XLSX/S3 e importadores
que conservan su restricción loopback. Backend interno `http://opensearch:9200`.

Swagger devolvió HTTP 200 a través del Service en `127.0.0.1:18000`; la consulta
`tea` devolvió 52 resultados. El Uvicorn anterior del host se detuvo. El port-forward
de OpenSearch para administración puede seguir activo, pero no participa del
recorrido de consultas de esta API. `/version` expone el commit de la imagen.

Falla controlada: se desplegó temporalmente una réplica con backend
`http://127.0.0.1:1`. Liveness 200 y readiness 503; la réplica anterior siguió
atendiendo. `rollout undo` restauró la plantilla sana y el rollout terminó bien.
No se detuvo OpenSearch ni se modificaron sus índices.

80 pruebas pasaron, incluida integración real. Consumo puntual del contenedor:
65.683.456 bytes en memory.current (aproximadamente 62,6 MiB); CPU acumulada
3.108.229 microsegundos, sin throttling en esa muestra. No es un benchmark de
capacidad. Metrics Server no está instalado; `kubectl top` no está disponible.

Guía reproducible y explicación de ECR/EKS/ECS/Fargate:
[API-KUBERNETES.md](API-KUBERNETES.md). AWS y worker de eventos no se desplegaron.
Pendiente pedagógico: que Fernando recorra el ejercicio y explique los componentes.
Pendiente técnico separado: CI remoto, prueba de imagen defectuosa (distinta del
rollback de configuración ya probado), reemplazo manual de Pod y evaluación de carga.


## Evolución posterior — calidad de búsqueda, 11/12/2026

Por pedido de Fernando se priorizó mapping/analyzer, campos de catálogo,
`multi_match`, evaluación y reemplazo de la pantalla dentro de OpenSearch
Dashboards. Implementado y validado en [SEARCH-QUALITY.md](SEARCH-QUALITY.md).
La API desplegada usa la imagen del commit `3d56981c2dba950c0a8911e770d05069d588a202`.
84 pruebas pasan; los 13 casos también se verificaron por HTTP a través del
Service y coinciden con la evaluación directa. Swagger y readiness devuelven 200.
Se conservan 3.360 productos y 203.422 transacciones; el índice anterior y el
dashboard de ventas están preservados. La siguiente etapa sigue siendo logs.


## Prioridad actual — negocio, 12/12/2026

Fernando pidió posponer depuración y métricas internas. La portada ahora muestra
ventas históricas, cancelaciones, unidades, evolución mensual y productos/países.
Definiciones, límites y reproducción: [BUSINESS-DASHBOARD.md](BUSINESS-DASHBOARD.md).
Las pantallas de calidad permanecen separadas. Logs/OpenTelemetry quedan para otra
etapa; no agregar infraestructura antes de entender estas métricas de negocio.
