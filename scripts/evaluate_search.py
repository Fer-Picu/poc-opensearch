"""Offline known-item evaluation. Writes synthetic evaluation metadata, not request logs."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from time import perf_counter
import uuid

import requests

from scripts.ingest import local_url
from search_api.main import build_query

CASES = Path(__file__).resolve().parents[1] / 'evaluation/queries.json'
RESULT_INDEX = 'search-quality-evaluations-v1'


def baseline_query(case, k):
    """Frozen v1 query, so comparing against a candidate never changes the baseline."""
    filters = [{'term': {'countries': case['country']}}] if case.get('country') else []
    return {'size': k, 'track_total_hits': True, 'timeout': '2s', 'query': {'bool': {
        'filter': filters, 'minimum_should_match': 1, 'should': [
            {'term': {'product_id': {'value': case['q'].upper(), 'boost': 10}}},
            {'match': {'description': {'query': case['q'], 'operator': 'and'}}}]}},
        'sort': [{'_score': 'desc'}, {'product_id': 'asc'}]}


def score_case(case, ids, total, k):
    if case.get('expect_zero'):
        return {'passed': int(total == 0), 'first_relevant_rank': None, 'reciprocal_rank': None}
    ranks = [i + 1 for i, product in enumerate(ids[:k]) if product in case['relevant_ids']]
    rank = min(ranks) if ranks else None
    return {'passed': int(rank is not None), 'first_relevant_rank': rank,
            'reciprocal_rank': 1 / rank if rank else 0.0}


def evaluate(url, baseline, candidate):
    spec = json.loads(CASES.read_text())
    k = spec['k']
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    rows = []
    with requests.Session() as session:
        session.trust_env = False
        for variant, index in [('baseline', baseline), ('candidate', candidate)]:
            for case in spec['cases']:
                query = baseline_query(case, k) if variant == 'baseline' else build_query(
                    case['q'], case.get('country'), None, 0, k)
                start = perf_counter()
                r = session.post(f'{local_url(url)}/{index}/_search',
                    params={'allow_partial_search_results': 'false'}, json=query, timeout=(3, 10))
                elapsed = (perf_counter() - start) * 1000
                r.raise_for_status()
                data = r.json()
                if data.get('timed_out') or data.get('_shards', {}).get('failed'):
                    raise RuntimeError('Evaluation received partial search results')
                ids = [h['_id'] for h in data['hits']['hits']]
                total = data['hits']['total']['value']
                rows.append(dict(run_id=run_id, variant=variant, index_name=index,
                    case_id=case['id'], kind=case['kind'], query=case['q'],
                    country=case.get('country', ''), relevant_ids=case.get('relevant_ids', []),
                    expected_zero=case.get('expect_zero', False), total=total,
                    zero_results=int(total == 0), top_ids=', '.join(ids), k=k,
                    took_ms=data['took'], latency_ms=round(elapsed, 2),
                    **score_case(case, ids, total, k)))
    return {'run_id': run_id, 'suite_version': spec['version'],
            'judgment_source': spec['judgment_source'], 'rows': rows}


def store_report(url, report):
    properties = {name: {'type': 'keyword'} for name in ['run_id', 'variant', 'index_name',
        'case_id', 'kind', 'query', 'country', 'relevant_ids', 'top_ids']}
    properties.update({name: {'type': 'integer'} for name in ['passed', 'first_relevant_rank',
        'total', 'zero_results', 'k', 'took_ms']})
    properties.update({name: {'type': 'double'} for name in ['reciprocal_rank', 'latency_ms']})
    properties['expected_zero'] = {'type': 'boolean'}
    with requests.Session() as session:
        session.trust_env = False
        root = local_url(url)
        response = session.head(f'{root}/{RESULT_INDEX}', timeout=10)
        if response.status_code == 404:
            session.put(f'{root}/{RESULT_INDEX}', json={'settings': {'number_of_shards': 1,
                'number_of_replicas': 0}, 'mappings': {'dynamic': 'strict', 'properties': properties}}, timeout=10).raise_for_status()
        else:
            response.raise_for_status()
        for row in report['rows']:
            identifier = f"{row['run_id']}-{row['variant']}-{row['case_id']}"
            session.put(f'{root}/{RESULT_INDEX}/_doc/{identifier}', json=row, timeout=10).raise_for_status()
        session.post(f'{root}/{RESULT_INDEX}/_refresh', timeout=10).raise_for_status()


def evaluate_before_activate(url, candidate, previous):
    if len(previous) != 1:
        raise ValueError('Evaluation requires exactly one existing baseline snapshot')
    report = evaluate(url, previous[0], candidate)
    folder = Path('local'); folder.mkdir(exist_ok=True)
    path = folder / f"search-evaluation-{report['run_id']}.json"
    path.write_text(json.dumps(report, indent=2) + '\n')
    store_report(url, report)
    failures = [r['case_id'] for r in report['rows'] if r['variant'] == 'candidate' and not r['passed']]
    if failures:
        raise ValueError(f'Candidate evaluation failed; alias unchanged: {failures}. Report: {path}')
    print(f'Evaluation passed: {path}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--search-url', default='http://127.0.0.1:19200')
    parser.add_argument('--baseline', required=True)
    parser.add_argument('--candidate', required=True)
    parser.add_argument('--store', action='store_true')
    args = parser.parse_args()
    report = evaluate(args.search_url, args.baseline, args.candidate)
    if args.store:
        store_report(args.search_url, report)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
