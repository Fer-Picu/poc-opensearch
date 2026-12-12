"""Human-readable interpretation of a fixed search evaluation; no search behavior changes."""
import html
import re

import requests

from scripts.ingest import local_url


def md(value):
    value = html.escape(str(value)).replace('\n', ' ')
    return re.sub(r'([\\`*_{}\[\]()|])', r'\\\1', value)


def compare(report):
    baseline = {r['case_id']: r for r in report['rows'] if r['variant'] == 'baseline'}
    candidate = {r['case_id']: r for r in report['rows'] if r['variant'] == 'candidate'}
    if not baseline or baseline.keys() != candidate.keys():
        raise ValueError('The report must contain paired baseline/candidate cases')
    pairs = []
    for key, after in candidate.items():
        before = baseline[key]
        if any(before[field] != after[field] for field in ('query', 'country', 'expected_zero', 'relevant_ids', 'k')):
            raise ValueError(f'Case contract differs between variants: {key}')
        old = before['passed'] if after['expected_zero'] else before['reciprocal_rank']
        new = after['passed'] if after['expected_zero'] else after['reciprocal_rank']
        change = 'improved' if new > old else 'regressed' if new < old else 'unchanged'
        pairs.append((before, after, change))
    return pairs


def product_titles(search_url, report):
    grouped = {}
    for row in report['rows']:
        ids = set(row['relevant_ids']) | {s for s in row['top_ids'].split(', ') if s}
        grouped.setdefault(row['index_name'], set()).update(ids)
    titles = {}
    with requests.Session() as session:
        session.trust_env = False
        for index, ids in grouped.items():
            response = session.post(f'{local_url(search_url)}/{index}/_mget',
                json={'ids': sorted(ids)}, timeout=(3, 15))
            response.raise_for_status()
            for doc in response.json()['docs']:
                if doc.get('found'):
                    source = doc['_source']
                    titles[(index, doc['_id'])] = source.get('title') or source.get('description') or doc['_id']
    return titles


def story_panels(report, titles):
    pairs = compare(report)
    improved = [p for p in pairs if p[2] == 'improved']
    regressed = [p for p in pairs if p[2] == 'regressed']
    targets = [p for p in pairs if not p[1]['expected_zero']]
    found_before = sum(bool(b['first_relevant_rank']) for b, a, _ in targets)
    found_after = sum(bool(a['first_relevant_rank']) for b, a, _ in targets)
    empty_recovered = sum(b['zero_results'] and not a['zero_results'] for b, a, _ in targets)
    negatives = len(pairs) - len(targets)
    k = pairs[0][1]['k']
    run = md(report['run_id'])
    def title(row, identifier):
        return md(titles.get((row['index_name'], identifier), identifier))
    def expected(row):
        return ' / '.join(title(row, i) for i in row['relevant_ids']) or 'Ningún producto'
    def outcome(row):
        if row['expected_zero']:
            return 'Sin resultados: correcto' if row['total'] == 0 else f"{row['total']} resultados inesperados"
        rank = row['first_relevant_rank']
        if rank:
            return f'Esperado en puesto **{rank}**'
        return 'Sin resultados' if row['total'] == 0 else f'Esperado fuera del top {k}'
    def lookup(row):
        from urllib.parse import urlencode
        params = {'q': row['query'], 'limit': 5}
        if row['country']:
            params['country'] = row['country']
        return 'http://127.0.0.1:18000/products?' + urlencode(params)
    def examples(selected):
        text = '| Búsqueda | Producto esperado | Antes | Ahora |\n| --- | --- | --- | --- |\n'
        for before, after, _ in selected:
            query = md(after['query'])
            if after['country']:
                query += ' · país: ' + md(after['country'])
            text += f'| [{query}]({lookup(after)}) | {expected(after)} | {outcome(before)} | {outcome(after)} |\n'
        return text
    panels = []
    def add(key, heading, body, x, y, w, h):
        panels.append(dict(id='sq-story-' + key, title=heading, markdown=body,
                           x=x, y=y, w=w, h=h))
    add('intro', 'Qué cambió en el buscador', f'''## ¿Encontramos el producto que buscábamos?
**Mejoras: {len(improved)} consultas. Retrocesos: {len(regressed)}.** Recuperamos {empty_recovered} búsquedas que antes no devolvían nada.

Prueba guardada: **{len(pairs)} consultas elegidas**, no tráfico real. Antes = búsqueda v1; ahora = v2. Los ejemplos de abajo explican la diferencia.''', 0, 0, 48, 7)
    add('improved', 'Mejoras comprobadas', f'''# {len(improved)}
**consultas mejoraron**

{empty_recovered} dejaron de devolver cero resultados.''', 0, 7, 16, 8)
    add('regressed', 'Para revisar', f'''# {len(regressed)}
**casos para revisar**

El producto esperado bajó de posición o dejó de cumplir el control.''', 16, 7, 16, 8)
    add('found', 'Productos esperados encontrados', f'''# {found_after} / {len(targets)}
**productos esperados en top {k}**

Antes: **{found_before} / {len(targets)}**. No implica puesto 1.''', 32, 7, 16, 8)
    add('examples', 'Antes y después · consultas que mejoraron',
        (examples(improved) if improved else 'No hay mejoras en esta ejecución.') +
        '\n**Hacé clic en una búsqueda para repetirla en la API actual** (abre JSON; los datos de esta tabla son la evaluación guardada).',
        0, 15, 48, max(12, 4 + len(improved) * 2))
    y = 15 + max(12, 4 + len(improved) * 2)
    detail = ''
    for before, after, _ in regressed:
        detail += f"### Búsqueda: {md(after['query'])}\nEsperábamos **{expected(after)}**. {outcome(before)} → {outcome(after)}.\n\n"
        for label, row in [('Antes', before), ('Ahora', after)]:
            ids = [s for s in row['top_ids'].split(', ') if s][:3]
            detail += '**' + label + ':** ' + '; '.join(
                f'{n}. {title(row, i)} — código **{md(i)}**' for n, i in enumerate(ids, 1)) + '\n\n'
    if not regressed:
        detail = 'No se detectaron retrocesos en los casos evaluados.'
    add('attention', 'Qué todavía no está resuelto', detail, 0, y, 48, max(10, len(regressed) * 9))
    y += max(10, len(regressed) * 9)
    add('next', 'La próxima decisión', '''## Revisar la regla de códigos
`85123a` y `85123A` existen como IDs distintos. La búsqueda actual prioriza la coincidencia exacta escrita; el juicio de evaluación esperaba el código en mayúsculas.

**Pendiente:** decidir si deben seguir siendo variantes distintas o representar un mismo producto. No unificarlos sólo para mejorar una métrica.

Después, elegir 10–20 búsquedas nuevas y decidir qué productos deberían aparecer primero. Probar errores de escritura, búsquedas amplias y sinónimos que hoy no están evaluados.''', 0, y, 48, 10)
    y += 10
    add('all', 'Todas las consultas · comparación en una sola tabla', examples(pairs), 0, y, 48, 24)
    y += 24
    add('method', 'Alcance y detalle técnico', f'''**Evaluación guardada:** {run}. Los paneles de esta portada son un resumen fijo de esa ejecución; no cambian con el filtro superior ni el selector de fechas.

Además hay {negatives} controles donde lo correcto es no encontrar nada. Los productos esperados fueron propuestos por el desarrollador y requieren revisión de Fernando. Encontrarlos en top {k} no prueba que todos los resultados sean relevantes, ni que funcione igual para búsquedas nuevas. No es un benchmark de velocidad.

[Ver métricas y tablas técnicas](/app/dashboards#/view/search-quality-technical) · [Probar consultas en Swagger](http://127.0.0.1:18000/docs) · [Dashboard de ventas archivado](/app/dashboards#/view/online-retail-sales-archive)

**Cómo se actualiza:** ejecutar de nuevo la evaluación e instalar su reporte. Logs y métricas de tráfico real siguen pendientes.''', 0, y, 48, 9)
    return panels
