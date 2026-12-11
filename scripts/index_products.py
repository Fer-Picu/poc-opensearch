"""Build a product search snapshot from validated, sanitized monthly samples.

Publish through an alias only after all writes/counts succeed. Retain old snapshots
for rollback; no transaction documents or existing indices are deleted.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
import uuid

import requests

from scripts.ingest import check_bulk, local_url
from scripts.ingest_retail import validate_sample

from search_api.config import ALIAS
MAPPING = Path(__file__).resolve().parents[1] / 'opensearch/online-retail-products-v2.json'


def build_products(folders):
    products, provenance, seen_months = {}, [], set()
    for folder in sorted(folders):
        payload = (folder / 'transactions.jsonl').read_bytes()
        manifest = json.loads((folder / 'manifest.json').read_text())
        records = validate_sample(payload, manifest)
        month = manifest['month']
        if month in seen_months:
            raise ValueError('Duplicate sample month')
        seen_months.add(month)
        provenance.append({'month': month, 'sha256': manifest['sha256']})
        for record in records:
            d = record['document']
            if d['line_type'] != 'sale' or not d['description']:
                continue
            key = d['product_id']
            # Source-row ID breaks same-day ties reproducibly, not chronologically.
            order = (d['invoice_date'], record['id'])
            if key not in products:
                products[key] = {
                    'product_id': key, 'description': d['description'],
                    'countries': set(), 'first_seen': d['invoice_date'],
                    'last_seen': d['invoice_date'], 'sale_line_count': 0,
                    '_description_order': order, 'description_variants': set(),
                }
            p = products[key]
            p['countries'].add(d['country'])
            p['description_variants'].add(d['description'])
            p['first_seen'] = min(p['first_seen'], d['invoice_date'])
            p['last_seen'] = max(p['last_seen'], d['invoice_date'])
            p['sale_line_count'] += 1
            if order > p['_description_order']:
                p['description'], p['_description_order'] = d['description'], order
    result = []
    for key in sorted(products):
        p = products[key]
        p.pop('_description_order')
        p['countries'] = sorted(p['countries'])
        p['title'] = p['description']
        p['description_variants'] = sorted(p['description_variants'])
        p['description_variant_count'] = len(p['description_variants'])
        tokens = set(re.findall(r'[a-z]+', p['title'].lower()))
        p['colors'] = sorted(tokens & {'red', 'blue', 'green', 'yellow', 'pink',
            'purple', 'white', 'black', 'cream', 'orange', 'brown', 'grey', 'silver', 'gold'})
        p['colors_source'] = 'title_tokens_v1'
        p['catalog_source'] = 'historical_sales_projection'
        result.append(p)
    if not result:
        raise ValueError('No searchable products; refusing to publish an empty snapshot')
    return result, provenance


def publish(products, provenance, url, before_activate=None):
    url = local_url(url)
    mapping = json.loads(MAPPING.read_text())
    fingerprint = hashlib.sha256(json.dumps(products, sort_keys=True).encode()).hexdigest()
    mapping['mappings']['_meta'] = {
        'dataset': 'UCI Online Retail', 'projection_version': 2,
        'sample_months': provenance, 'products_sha256': fingerprint,
    }
    index = f'{ALIAS}-v2-{uuid.uuid4().hex}'
    with requests.Session() as session:
        session.trust_env = False
        def request(method, path, **kwargs):
            response = session.request(method, url + path, timeout=(5, 60), **kwargs)
            response.raise_for_status()
            return response.json()
        # Capture only the indices owned by this projection before creating anything.
        response = session.get(f'{url}/_alias/{ALIAS}', timeout=(5, 10))
        if response.status_code == 404:
            previous = []
        else:
            response.raise_for_status()
            previous = list(response.json())
        if any(not re.fullmatch(rf'{ALIAS}-v[12]-[a-zA-Z0-9]+', name) for name in previous):
            raise ValueError('Alias points outside product snapshots; refusing to replace it')
        request('PUT', '/' + index, json=mapping)
        for start in range(0, len(products), 500):
            batch = products[start:start + 500]
            lines = []
            for product in batch:
                lines.extend([json.dumps({'index': {'_id': product['product_id']}}),
                              json.dumps(product)])
            result = request('POST', f'/{index}/_bulk',
                             data=('\n'.join(lines) + '\n').encode(),
                             headers={'Content-Type': 'application/x-ndjson'})
            check_bulk(result, len(batch))
        request('POST', f'/{index}/_refresh')
        if request('GET', f'/{index}/_count')['count'] != len(products):
            raise ValueError('Product count mismatch; alias was not switched')
        if before_activate is not None:
            before_activate(index, previous)
        actions = [{'remove': {'index': old, 'alias': ALIAS}} for old in previous]
        actions.append({'add': {'index': index, 'alias': ALIAS}})
        request('POST', '/_aliases', json={'actions': actions})
    return {'alias': ALIAS, 'index': index, 'products': len(products),
            'previous_indices_retained': previous, 'sha256': fingerprint}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=Path('data/online-retail'))
    parser.add_argument('--search-url', default='http://127.0.0.1:19200')
    parser.add_argument('--evaluate', action='store_true', help='Evaluate baseline and candidate before switching alias')
    args = parser.parse_args()
    folders = [p.parent for p in args.data_dir.glob('*/manifest.json')]
    products, provenance = build_products(folders)
    callback = None
    if args.evaluate:
        from scripts.evaluate_search import evaluate_before_activate
        callback = lambda index, previous: evaluate_before_activate(args.search_url, index, previous)
    print(json.dumps(publish(products, provenance, args.search_url, callback), indent=2))


if __name__ == '__main__':
    main()
