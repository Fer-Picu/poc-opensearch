# Dashboard de negocio

Portada: http://127.0.0.1:15601/app/dashboards#/view/online-retail-weekly-sales-category

Responde cuánto se vendió, cómo evolucionó y qué productos y países aportaron
más importe. Fuente: `online-retail-transactions-v1`, enero–junio de 2011.
No representa actividad actual, dinero cobrado ni beneficio.

## Definiciones y validación

Comprobación contra OpenSearch el 12/12/2026, semestre completo:

| Métrica | Cálculo | Resultado |
|---|---|---:|
| Ventas | Suma `line_amount_gbp`, `line_type=sale` | 3.868.017,820 GBP |
| Cancelaciones | Misma suma, `line_type=cancellation`, con signo | −353.726,610 GBP |
| Ajustes | Misma suma, `line_type=adjustment`, separado | 134.702,531 GBP |
| Unidades vendidas | Suma `quantity`, `line_type=sale` | 2.140.449 |

Los indicadores redondean importes a dos decimales; el origen admite tres.
Cancelaciones no es una tasa de pedidos cancelados ni prueba de un reembolso.
No se presentan margen, cobros o conversión: faltan costes, pagos y navegación.
Se excluyen categorías por el error conocido de clasificación FEE/COFFEE.

Los gráficos consultan el índice y responden al período y filtros del dashboard.
El período inicial es el semestre en UTC; el navegador puede mostrar los límites
en su zona local. Comparar meses completos: un rango parcial recorta importes.
El tooltip mensual muestra variación respecto al mes anterior visible.
Los rankings consideran ventas; cada producto conserva su código y una descripción
reciente dentro del período. Los países no indican disponibilidad comercial actual.

Se verificó visualmente el filtro de junio: ventas 738.751,87 GBP,
cancelaciones −70.616,78 GBP y 389.826 unidades.

## Reproducir

Con Dashboards accesible en 15601 y las transacciones cargadas:

```bash
.venv/bin/python -m scripts.business_dashboard
```

El instalador exporta una copia previa a `local/dashboard-backups/` (ignorado por
Git), conserva la portada anterior en `search-quality-archive` y reutiliza la URL
principal. No modifica transacciones, productos ni API. La pantalla técnica sigue
en `search-quality-technical`; logs/OpenTelemetry quedan para otra etapa.

Después de reiniciar el equipo, esperar los Pods y restablecer el acceso local:

```bash
kubectl --context kind-poc-opensearch -n catalog-search rollout status deployment/dashboards
kubectl --context kind-poc-opensearch -n catalog-search port-forward svc/dashboards 15601:5601 --address=127.0.0.1
```

Abrir la URL de portada sin parámetros antiguos de fecha: `now-15m` no encuentra
transacciones de 2011. La portada guarda el período histórico correcto.
