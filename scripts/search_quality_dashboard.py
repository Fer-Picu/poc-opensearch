"""Replace the local sales dashboard with a reproducible offline search-quality view."""
import argparse
import json
from pathlib import Path

import requests

from scripts.ingest import local_url
from scripts.evaluate_search import RESULT_INDEX
from scripts.search_quality_story import product_titles, story_panels

DASHBOARD = 'online-retail-weekly-sales-category'
PATTERN = 'search-quality-evaluations'


def install(dashboards_url, report, search_url="http://127.0.0.1:19200"):
    stories = story_panels(report, product_titles(search_url, report))
    root = local_url(dashboards_url)
    run = report['run_id']
    with requests.Session() as session:
        session.trust_env = False
        session.headers['osd-xsrf'] = 'search-quality-lab'
        def request(method, path, **kwargs):
            response = session.request(method, root + path, timeout=30, **kwargs)
            response.raise_for_status()
            return response
        def put(kind, identifier, attributes, references=None):
            return request('POST', f'/api/saved_objects/{kind}/{identifier}?overwrite=true',
                json={'attributes': attributes, 'references': references or []})

        original = request('GET', f'/api/saved_objects/dashboard/{DASHBOARD}').json()
        folder = Path('local/dashboard-backups'); folder.mkdir(parents=True, exist_ok=True)
        export = request('POST', '/api/saved_objects/_export', json={
            'objects': [{'type': 'dashboard', 'id': DASHBOARD}], 'includeReferencesDeep': True})
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        backup = folder / f'{run}-{stamp}.ndjson'
        if not backup.exists():
            backup.write_text(export.text)
        # Preserve the sales dashboard once, without overwriting an existing archive.
        archive = session.get(root + '/api/saved_objects/dashboard/online-retail-sales-archive', timeout=10)
        if archive.status_code == 404:
            attributes = dict(original['attributes'])
            attributes['title'] = 'Archivo — ' + attributes['title']
            request('POST', '/api/saved_objects/dashboard/online-retail-sales-archive',
                json={'attributes': attributes, 'references': original.get('references', [])})
        else:
            archive.raise_for_status()

        fields = []
        for name, value in report['rows'][0].items():
            field_type = 'boolean' if name == 'expected_zero' else (
                'number' if name in {'k','total','zero_results','passed','first_relevant_rank',
                                    'reciprocal_rank','took_ms','latency_ms'} else 'string')
            fields.append({'name': name, 'type': field_type, 'searchable': True,
                           'aggregatable': True, 'readFromDocValues': True})
        put('index-pattern', PATTERN, {'title': RESULT_INDEX, 'fields': json.dumps(fields)})
        refs = [{'name': 'kibanaSavedObjectMeta.searchSourceJSON.index',
                 'type': 'index-pattern', 'id': PATTERN}]
        panels, references = [], []
        def panel(identifier, title, state, x, y, w, h, extra_query=''):
            state['title'] = title
            source = {'index': PATTERN, 'query': {'language': 'kuery',
                'query': f'run_id: "{run}"' + (f' and ({extra_query})' if extra_query else '')}, 'filter': []}
            put('visualization', identifier, {'title': title, 'visState': json.dumps(state),
                'uiStateJSON': '{}', 'description': 'Offline synthetic query suite; not live request metrics.',
                'version': 1, 'kibanaSavedObjectMeta': {'searchSourceJSON': json.dumps(source)}}, refs)
            n = str(len(panels))
            panels.append({'version': '3.10.0', 'type': 'visualization',
                'gridData': {'x':x,'y':y,'w':w,'h':h,'i':n}, 'panelIndex':n,
                'embeddableConfig': {}, 'panelRefName': 'panel_' + n})
            references.append({'name':'panel_' + n, 'id':identifier, 'type':'visualization'})

        def metric(identifier, agg_type, field=None, label=None):
            params = {}
            if field: params['field'] = field
            if label: params['customLabel'] = label
            return {'id':identifier,'enabled':True,'type':agg_type,'schema':'metric','params':params}
        def terms(identifier, field, size=20):
            return {'id':identifier,'enabled':True,'type':'terms','schema':'bucket',
                    'params':{'field':field,'size':size,'order':'asc','orderBy':'_key',
                              'otherBucket':False,'missingBucket':False}}
        def table(aggs):
            return {'type':'table','params':{'perPage':20,'showPartialRows':False,
                'showMetricsAtAllLevels':False,'sort':{'columnIndex':None,'direction':None},
                'showTotal':False,'totalFunc':'sum'},'aggs':aggs}
        candidate_rows = [r for r in report['rows'] if r['variant'] == 'candidate']
        case_count = len(candidate_rows)
        negative_count = sum(r['expected_zero'] for r in candidate_rows)
        k = candidate_rows[0]['k']
        markdown = f'''# Calidad de búsqueda · laboratorio
**Ejecución:** `{run}` · **{case_count} consultas**, top {k} · baseline: query v1 / snapshot anterior · candidate: multi_match / mapping v2.

**MRR@10** = media de 1 / posición del primer producto esperado. Sólo consultas con producto esperado; los {negative_count} controles negativos quedan fuera. Etiquetas propuestas por el desarrollador, pendientes de revisión humana; no son juicios exhaustivos ni tráfico real.

**Passed** exige encontrar un producto esperado entre los primeros 10, o cero resultados si es un control negativo. **Zero results** se calcula sólo para consultas que deberían encontrar productos. Son métricas offline; no prueban calidad global ni rendimiento en producción.

[Probar API / Swagger](http://127.0.0.1:18000/docs) · [Ventas anteriores (archivo)](/app/dashboards#/view/online-retail-sales-archive)

**Catálogo histórico:** título y variantes observadas; colores derivados del título. Sin stock, marca o precio vigente. Ejecución fija: el selector de tiempo no aplica; el buscador superior filtra esta evaluación. Logs y monitoreo quedan para después.'''
        panel('sq-context','Qué estamos evaluando', {'type':'markdown','params':{'markdown':markdown,'openLinksInNewTab':True},'aggs':[]},0,0,48,13)
        panel('sq-summary','Comparación · MRR@10 y casos aprobados',table([
            metric('1','avg','reciprocal_rank','MRR@10 (con objetivo)'),
            metric('2','sum','passed','Casos aprobados'),metric('3','count',label='Casos'),
            terms('4','variant')]),0,13,24,10)
        panel('sq-empty','Consultas sin resultados · excluye controles negativos',table([
            metric('1','sum','zero_results','Sin resultados'),metric('2','count',label='Consultas con objetivo'),
            metric('3','avg','zero_results','Fracción sin resultados'), terms('4','variant')]),24,13,24,10,
            'expected_zero: false')
        for variant, x in [('baseline',0),('candidate',24)]:
            panel('sq-cases-'+variant,'Detalle por consulta · '+variant,table([
                metric('1','max','first_relevant_rank','Posición esperada (vacío = ausente/control)'),
                metric('2','max','reciprocal_rank','RR@10'),metric('3','max','passed','Passed (1/0)'),
                metric('4','max','total','Coincidencias'),terms('5','case_id'),terms('6','query')]),
                x,23,24,18,f'variant: "{variant}"')
        panel('sq-results','Resultados candidato · orden de IDs devueltos',table([
            metric('1','max','took_ms','OpenSearch took ms (muestra)'),terms('2','case_id'),
            terms('3','top_ids')]),0,41,48,17,'variant: "candidate" and expected_zero: false')
        panel('sq-timing','Tiempos de evaluación · una muestra por consulta, no benchmark',table([
            metric('1','avg','took_ms','Media took ms'),metric('2','avg','latency_ms','Media HTTP ms'),
            terms('3','variant')]),0,58,48,9)
        put('dashboard', 'search-quality-technical', {'title':'Calidad de búsqueda — detalle técnico',
            'description':'Evaluación offline de búsquedas; reemplaza la vista principal de ventas (archivada).',
            'panelsJSON':json.dumps(panels),'optionsJSON':json.dumps({'useMargins':True,'hidePanelTitles':False}),
            'version':1,'timeRestore':False,
            'kibanaSavedObjectMeta':{'searchSourceJSON':json.dumps({'query':{'language':'kuery','query':''},'filter':[]})}},references)
        panels, references = [], []
        for story in stories:
            panel(story['id'], story['title'], {'type':'markdown',
                'params':{'markdown':story['markdown'],'openLinksInNewTab':True},'aggs':[]},
                story['x'], story['y'], story['w'], story['h'])
        put('dashboard', DASHBOARD, {'title':'Calidad de búsqueda — qué mejoró y qué falta',
            'description':'Comparación con ejemplos de productos y decisiones pendientes. Evaluación guardada, no tráfico real.',
            'panelsJSON':json.dumps(panels),
            'optionsJSON':json.dumps({'useMargins':True,'hidePanelTitles':False}),
            'version':1,'timeRestore':False,
            'kibanaSavedObjectMeta':{'searchSourceJSON':json.dumps({
                'query':{'language':'kuery','query':''},'filter':[]})}},references)
        print(f'{root}/app/dashboards#/view/{DASHBOARD}')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report',type=Path)
    parser.add_argument('--dashboards-url',default='http://127.0.0.1:15601')
    parser.add_argument('--search-url',default='http://127.0.0.1:19200')
    args=parser.parse_args()
    install(args.dashboards_url,json.loads(args.report.read_text()),args.search_url)


if __name__ == '__main__':
    main()
