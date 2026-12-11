# Hito 1: contrato de búsqueda y CI

## Reproducir

Desde la raíz del worktree, con Python 3.13:

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pytest -q -m 'not integration'
```

Para integración local, verificar primero el contexto y abrir un port-forward de
administración en una terminal separada si no hay uno activo en 19200:

```bash
kubectl --context kind-poc-opensearch -n catalog-search get pods,svc
kubectl --context kind-poc-opensearch -n catalog-search port-forward --address 127.0.0.1 service/opensearch 19200:9200
```

```bash
OPENSEARCH_TEST_URL=http://127.0.0.1:19200 .venv/bin/python -m pytest -q
```

Sin `OPENSEARCH_TEST_URL`, la integración se omite explícitamente. Con la variable
presente, una conexión fallida hace fallar el test; no se oculta como skip. No se
descarga el dataset. Sólo se crean dos productos sintéticos en un índice único
`test-search-<uuid>` con alias propio. El finally elimina ese índice concreto.
Si el proceso se interrumpe por fuerza, puede quedar ese recurso de prueba:
inspeccionarlo antes de eliminar su nombre exacto; nunca borrar con comodines.

## Qué demuestra cada capa

- `test_search_api.py`: forma del DSL de consulta; no demuestra respuestas HTTP
  ni la interpretación del analyzer por OpenSearch.
- `test_search_http.py`: validación de entradas, filtros, paginación, respuestas,
  timeout, conexión fallida, resultados parciales y probes con backend controlado.
  Un producto ausente devuelve 404; un índice ausente devuelve 503.
- `test_index_products.py`: proyección reproducible, exclusiones, validación de
  muestras y bloqueo del cambio de alias ante bulk/conteo/refresh fallidos.
- `test_search_integration.py`: mapping y analyzer reales, alias, búsqueda textual,
  código exacto, filtros y paginación por el contrato HTTP usando OpenSearch real.

Liveness responde sin consultar OpenSearch. Readiness consulta el alias de
productos. Todavía no son probes de Kubernetes: eso se valida en el hito 3.

## Ejercicio de falla reversible

Antes de ejecutarlo, predecir: si el publicador ignora un error de bulk, ¿qué
impide publicar un snapshot incompleto cuando el conteo simulado coincide?

Este comando cambia la función únicamente en memoria y debe terminar con código
1 y un test fallido (`DID NOT RAISE`):

```bash
.venv/bin/python - <<'PY'
import pytest
from scripts import index_products
index_products.check_bulk = lambda result, expected: None
raise SystemExit(pytest.main(['-q', 'tests/test_index_products.py', '-k', 'bulk']))
PY
```

Recuperación: ejecutar normalmente las pruebas en un proceso nuevo. No hay
archivos ni recursos Kubernetes que restaurar.

```bash
.venv/bin/python -m pytest -q -m 'not integration'
```

Explicar después: ¿por qué un HTTP 200 del bulk no garantiza que todas sus
operaciones hayan salido bien? ¿Qué verifica el conteo? ¿Qué comprueba la prueba
real que el transporte simulado no puede comprobar?

## Estado y próximo paso

Validación local del 11/12/2026: 67 passed, una advertencia de deprecación de
TestClient/httpx. Workflow de GitHub preparado, aún sin ejecución remota.
Próximo hito: separar configuración/constantes de la API de los importadores,
crear imagen mínima no-root y probarla antes de agregar el Deployment.
