"""Install a business dashboard from historical invoice lines; preserve previous views."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import requests
from scripts.ingest import local_url

DASHBOARD = 'online-retail-weekly-sales-category'
INDEX = 'online-retail-transactions-v1'


def data(aggs, path):
    return {'url': {'%context%': True, '%timefield%': 'invoice_date', 'index': INDEX,
                    'body': {'size': 0, 'aggs': aggs}}, 'format': {'property': path}}


def spec(source, **kwargs):
    return {'$schema': 'https://vega.github.io/schema/vega-lite/v5.json',
            'data': source, 'width': 'container', 'height': 'container',
            'config': {'axis': {'labelFontSize': 12, 'titleFontSize': 13},
                       'view': {'stroke': None}}, **kwargs}


def selection(kind, aggs):
    return {'filter': {'term': {'line_type': kind}}, 'aggs': aggs}


def monthly():
    return {'months': {'date_histogram': {'field': 'invoice_date', 'calendar_interval': 'month',
                                         'time_zone': 'UTC', 'min_doc_count': 1},
        'aggs': {kind: selection(kind, {'amount': {'sum': {'field': 'line_amount_gbp'}}})
                 for kind in ['sale', 'cancellation', 'adjustment']}}}


def install(url):
    with requests.Session() as session:
        session.trust_env = False
        session.headers['osd-xsrf'] = 'business-lab'
        def request(method, path, **kwargs):
            r = session.request(method, local_url(url) + path, timeout=30, **kwargs)
            r.raise_for_status()
            return r
        def put(kind, identifier, attributes, references=None):
            request('POST', f'/api/saved_objects/{kind}/{identifier}?overwrite=true',
                    json={'attributes': attributes, 'references': references or []})
        current = request('GET', f'/api/saved_objects/dashboard/{DASHBOARD}').json()
        export = request('POST', '/api/saved_objects/_export', json={
            'objects': [{'type': 'dashboard', 'id': DASHBOARD}], 'includeReferencesDeep': True})
        folder = Path('local/dashboard-backups'); folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        (folder / f'before-business-{stamp}.ndjson').write_text(export.text)
        # Do not overwrite an existing archived search-quality view on subsequent runs.
        archived = session.get(local_url(url) + '/api/saved_objects/dashboard/search-quality-archive', timeout=10)
        if archived.status_code == 404:
            put('dashboard', 'search-quality-archive', current['attributes'], current.get('references', []))
        else:
            archived.raise_for_status()
        panels, references = [], []
        def panel(key, title, state, x, y, w, h):
            identifier = 'biz-' + key
            state['title'] = title
            put('visualization', identifier, {'title': title, 'visState': json.dumps(state),
                'uiStateJSON': '{}', 'version': 1,
                'kibanaSavedObjectMeta': {'searchSourceJSON': json.dumps({'query': {'language': 'kuery', 'query': ''}, 'filter': []})}})
            n = str(len(panels))
            panels.append({'version': '3.10.0', 'type': 'visualization', 'panelIndex': n,
                           'gridData': {'x':x,'y':y,'w':w,'h':h,'i':n},
                           'embeddableConfig': {}, 'panelRefName': 'panel_' + n})
            references.append({'name':'panel_' + n,'type':'visualization','id':identifier})
        def vega(key, title, chart, x, y, w, h):
            panel(key, title, {'type':'vega','params':{'spec':json.dumps(chart)},'aggs':[]}, x,y,w,h)
        def note(key, title, text, x,y,w,h):
            panel(key,title,{'type':'markdown','params':{'markdown':text,'openLinksInNewTab':True},'aggs':[]},x,y,w,h)
        note('intro','Ventas históricas · enero–junio de 2011',
             '**¿Cuánto se vendió, cómo evolucionó y qué productos aportaron más?**\n\n'
             'Importes en **GBP** del dataset histórico. Los gráficos y cifras consultan las transacciones '
             'y responden al período seleccionado. **No representan dinero cobrado ni beneficio.**',0,0,48,6)
        for key, title, kind, field, fmt, color, x in [
            ('sales','Importe de ventas · GBP','sale','line_amount_gbp',',.2f','#087e8b',0),
            ('cancel','Importe de cancelaciones · GBP (con signo)','cancellation','line_amount_gbp',',.2f','#b34747',16),
            ('units','Unidades en líneas de venta','sale','quantity',',.0f','#253d5b',32)]:
            source=data({'selected':selection(kind,{'value':{'sum':{'field':field}}})},'aggregations.selected.value')
            vega(key,title,spec(source,mark={'type':'text','fontSize':34,'color':color},
                encoding={'text':{'field':'value','type':'quantitative','format':fmt}}),x,6,16,6)
        for kind, title, color, x in [('sale','Ventas por mes · GBP','#087e8b',0),
                                     ('cancellation','Cancelaciones por mes · GBP','#b34747',24)]:
            chart=spec(data(monthly(),'aggregations.months.buckets'),
                transform=[{'calculate':f'datum.{kind}.amount.value','as':'amount'},
                    {'window':[{'op':'lag','field':'amount','as':'previous'}], 'sort':[{'field':'key'}]},
                    {'calculate':'datum.previous > 0 ? (datum.amount / datum.previous - 1) : null','as':'change'}],
                mark={'type':'line','point':True,'color':color},
                encoding={'x':{'field':'key','type':'temporal','axis':{'title':'Mes','format':'%b %Y'}},
                    'y':{'field':'amount','type':'quantitative','axis':{'title':'GBP','format':',.0f'},'scale':{'zero':True}},
                    'tooltip':[{'field':'key','type':'temporal','title':'Mes','format':'%Y-%m'},
                               {'field':'amount','type':'quantitative','title':'GBP','format':',.2f'}] +
                               ([{'field':'change','type':'quantitative','title':'Cambio vs mes anterior visible','format':'+.1%'}] if kind=='sale' else [])})
            vega(kind+'-monthly',title,chart,x,12,24,13)
        amount={'sum':{'field':'line_amount_gbp'}}
        for key, title, field, x in [('products','10 productos con mayor importe de venta','product_id',0),
                                     ('countries','10 países con mayor importe de venta','country',24)]:
            aggs={'amount':amount,'units':{'sum':{'field':'quantity'}}}
            if key=='products':
                aggs['label']={'top_hits':{'size':1,'sort':[{'invoice_date':'desc'}], '_source':['description']}}
            source=data({'sales':selection('sale',{'groups':{'terms':{'field':field,'size':10,
                'shard_size':10000,'order':{'amount':'desc'}},'aggs':aggs}})},'aggregations.sales.groups.buckets')
            transform=[{'calculate':'datum.amount.value','as':'amount'},
                       {'calculate':"datum.label.hits.hits[0]._source.description || datum.key" if key=='products' else 'datum.key','as':'label'}]
            # Keep IDs in labels so distinct products with identical descriptions are not merged visually.
            if key=='products':
                transform.append({'calculate':"datum.label + ' [' + datum.key + ']'",'as':'label'})
            chart=spec(source,transform=transform,mark={'type':'bar','color':'#087e8b'},
                encoding={'y':{'field':'label','type':'nominal','sort':'-x','axis':{'title':None,'labelLimit':210}},
                    'x':{'field':'amount','type':'quantitative','axis':{'title':'Ventas · GBP','format':',.0f'}},
                    'tooltip':[{'field':'label','title':'Producto' if key=='products' else 'País'},
                        {'field':'amount','type':'quantitative','title':'Ventas GBP','format':',.2f'},
                        {'field':'units.value','type':'quantitative','title':'Unidades','format':',.0f'},
                        {'field':'doc_count','type':'quantitative','title':'Líneas de venta','format':',.0f'}]})
            vega(key,title,chart,x,25,24,18)
        source=data({'types':{'terms':{'field':'line_type','size':3},'aggs':{'amount':amount}}},'aggregations.types.buckets')
        vega('reconcile','Ventas, cancelaciones y ajustes · importes separados',spec(source,
            transform=[{'calculate':"datum.key === 'sale' ? 'Ventas' : datum.key === 'cancellation' ? 'Cancelaciones' : 'Ajustes'",'as':'type'},
                       {'calculate':'datum.amount.value','as':'amount'}],
            mark={'type':'bar'},encoding={'y':{'field':'type','type':'nominal','axis':{'title':None}},
                'x':{'field':'amount','type':'quantitative','axis':{'title':'GBP con signo','format':',.0f'}},
                'color':{'field':'type','scale':{'domain':['Ventas','Cancelaciones','Ajustes'],
                         'range':['#087e8b','#b34747','#cb8c22']},'legend':None},
                'tooltip':[{'field':'type','title':'Clasificación'},
                    {'field':'amount','type':'quantitative','title':'GBP','format':',.3f'},
                    {'field':'doc_count','title':'Líneas','type':'quantitative','format':',.0f'}]}),0,43,48,10)
        note('definitions','Cómo interpretar estas cifras', '''**Ventas:** suma de `line_amount_gbp` sólo en líneas `sale`; unidades = suma de `quantity` con el mismo filtro.

**Cancelaciones:** suma con su signo en líneas `cancellation`. No es tasa de pedidos cancelados ni prueba de reembolsos. **Ajustes:** se muestran aparte; no sumarlos a ventas sin revisar su significado.

**Comparación mensual:** el tooltip de ventas muestra la variación respecto al mes anterior visible. Compará meses completos; un rango parcial también recorta sus importes. Los productos muestran una descripción reciente dentro del período, no un nombre comercial vigente.

**Alcance:** enero–junio de 2011; registros históricos, no actividad en vivo. Sin costes, pagos o eventos de navegación no podemos medir margen, cobros ni conversión. Las categorías se excluyen por su error conocido de clasificación.

Los importes principales se redondean a 2 decimales; el origen admite 3. [Evaluación de búsqueda archivada](/app/dashboards#/view/search-quality-archive) · [Detalle técnico separado](/app/dashboards#/view/search-quality-technical).''',0,53,48,13)
        put('dashboard',DASHBOARD,{'title':'Negocio — ventas, cancelaciones y productos',
            'description':'Métricas históricas de negocio. GBP; ventas, cancelaciones y ajustes separados.',
            'panelsJSON':json.dumps(panels),'optionsJSON':json.dumps({'useMargins':True,'hidePanelTitles':False}),
            'version':1,'timeRestore':True,'timeFrom':'2011-01-01T00:00:00.000Z','timeTo':'2011-06-30T23:59:59.999Z',
            'kibanaSavedObjectMeta':{'searchSourceJSON':json.dumps({'query':{'language':'kuery','query':''},'filter':[]})}},references)
        print(local_url(url)+'/app/dashboards#/view/'+DASHBOARD)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dashboards-url',default='http://127.0.0.1:15601')
    install(parser.parse_args().dashboards_url)
