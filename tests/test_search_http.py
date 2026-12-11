"""HTTP contract with a controlled OpenSearch transport; no running cluster needed."""
import json
from contextlib import contextmanager

import httpx
import pytest
from fastapi.testclient import TestClient
from search_api.main import create_app, Product

PRODUCT = dict(product_id='10001', description='BLUE TEA CUP', countries=['France'],
               first_seen='2011-01-01', last_seen='2011-01-02', sale_line_count=2)


def result(items=None, **extra):
    items = [PRODUCT] if items is None else items
    return dict(took=3, timed_out=False, _shards={'failed': 0},
                hits={'total': {'value': len(items)},
                      'hits': [{'_source': p, '_score': 1.0} for p in items]}, **extra)


@contextmanager
def api(handler):
    with httpx.Client(transport=httpx.MockTransport(handler), base_url='http://backend') as backend:
        with TestClient(create_app(backend)) as client:
            yield client


def test_search_filters_pagination_and_partial_policy():
    def backend(request):
        assert request.url.path == '/online-retail-products/_search'
        assert request.url.params['allow_partial_search_results'] == 'false'
        body = json.loads(request.content)
        assert (body['from'], body['size']) == (10, 5)
        assert body['query']['bool']['filter'] == [
            {'term': {'countries': 'France'}}, {'term': {'product_id': '10001'}}]
        assert body['query']['bool']['should'][2]['multi_match']['query'] == 'tea'
        return httpx.Response(200, json=result())
    with api(backend) as client:
        response = client.get('/products', params=dict(q=' tea ', country='France',
                              product_id='10001', offset=10, limit=5))
        assert response.status_code == 200
        assert response.json() == dict(total=1, offset=10, limit=5, took_ms=3,
                                      items=[{'product': Product(**PRODUCT).model_dump(), 'score': 1.0}])


def test_empty_search():
    with api(lambda r: httpx.Response(200, json=result([]))) as client:
        assert client.get('/products').json()['items'] == []
        assert client.get('/products').json()['total'] == 0


@pytest.mark.parametrize('params', [dict(q=''), dict(q='  '), dict(q='x'*201),
    dict(country=''), dict(product_id='!'), dict(offset=-1), dict(limit=0),
    dict(limit=51), dict(offset=999, limit=2), dict(offset='abc')])
def test_invalid_input_never_calls_backend(params):
    def backend(request):
        pytest.fail('Invalid input reached OpenSearch')
    with api(backend) as client:
        assert client.get('/products', params=params).status_code == 422


@pytest.mark.parametrize('failure', ['timeout', 'connection', '500', 'missing_index',
                                   'partial', 'timed_out', 'invalid_json'])
def test_backend_failure_is_503_and_liveness_is_independent(failure):
    calls = []
    def backend(request):
        calls.append(request)
        if failure == 'timeout':
            raise httpx.ReadTimeout('private backend detail')
        if failure == 'connection':
            raise httpx.ConnectError('private backend detail')
        if failure in ('500', 'missing_index'):
            return httpx.Response(500 if failure == '500' else 404, json={'error': 'private'})
        if failure == 'invalid_json':
            return httpx.Response(200, text='not json')
        data = result()
        data.update({'_shards': {'failed': 1}} if failure == 'partial' else {'timed_out': True})
        return httpx.Response(200, json=data)
    with api(backend) as client:
        assert client.get('/health/live').status_code == 200
        assert calls == []
        for path in ['/products', '/health/ready']:
            response = client.get(path)
            assert response.status_code == 503
            assert response.json() == {'detail': 'Search temporarily unavailable'}


def test_readiness_queries_product_alias():
    def backend(request):
        assert request.url.path == '/online-retail-products/_search'
        assert json.loads(request.content)['size'] == 0
        return httpx.Response(200, json=result([]))
    with api(backend) as client:
        assert client.get('/health/ready').json() == {'status': 'ready'}


@pytest.mark.parametrize('status,data,expected', [
    (200, {'_source': PRODUCT}, 200), (404, {'found': False}, 404),
    (404, {'error': 'index_not_found_exception'}, 503)])
def test_product_lookup_distinguishes_missing_product_from_missing_index(status, data, expected):
    def backend(request):
        assert request.url.path == '/online-retail-products/_doc/10001'
        return httpx.Response(status, json=data)
    with api(backend) as client:
        response = client.get('/products/10001')
        assert response.status_code == expected
        if expected == 200:
            assert response.json() == Product(**PRODUCT).model_dump()
