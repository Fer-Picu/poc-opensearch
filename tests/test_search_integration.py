"""Opt-in real OpenSearch check. Owns only a unique synthetic test index/alias."""
import json
import os
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from search_api import main
from scripts.index_products import MAPPING
from scripts.ingest import local_url


@pytest.mark.integration
def test_real_mapping_analyzer_search_filters_and_alias(monkeypatch):
    url = os.getenv('OPENSEARCH_TEST_URL')
    if not url:
        pytest.skip('Set OPENSEARCH_TEST_URL to a local test OpenSearch endpoint')
    url = local_url(url)
    name = 'test-search-' + uuid.uuid4().hex
    alias = name + '-alias'
    monkeypatch.setattr(main, 'ALIAS', alias)
    with httpx.Client(base_url=url, timeout=15, trust_env=False) as backend:
        def request(method, path, **kwargs):
            response = backend.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json()
        created = False
        try:
            request('PUT', '/' + name, json=json.loads(MAPPING.read_text()))
            created = True
            mapping = request('GET', f'/{name}/_mapping')[name]['mappings']
            assert mapping['dynamic'] == 'strict'
            assert mapping['properties']['product_id']['type'] == 'keyword'
            tokens = request('POST', f'/{name}/_analyze', json={
                'field': 'description', 'text': 'Blue TEA cup'})['tokens']
            assert [t['token'] for t in tokens] == ['blue', 'tea', 'cup']
            analyzed = request('POST', f'/{name}/_analyze', json={
                'field': 'title', 'text': 'CAFÉ Cups bowls bags'})['tokens']
            assert [t['token'] for t in analyzed] == ['cafe', 'cup', 'bowl', 'bag']
            for code, text, countries in [('10001', 'BLUE TEA CUP', ['France']),
                                           ('10002', 'RED TEA CUP', ['Spain'])]:
                request('PUT', f'/{name}/_doc/{code}', json=dict(
                    product_id=code, description=text, title=text, description_variants=[text], countries=countries,
                    first_seen='2011-01-01', last_seen='2011-01-02', sale_line_count=1))
            request('PUT', f'/{name}/_doc/AB123', json=dict(
                product_id='AB123', description='GREEN DISH', title='GREEN DISH',
                description_variants=['EMERALD VESSEL'], colors=['amber'], countries=['France'],
                first_seen='2011-01-01', last_seen='2011-01-02', sale_line_count=1))
            request('POST', f'/{name}/_refresh')
            request('POST', '/_aliases', json={'actions': [
                {'add': {'index': name, 'alias': alias}}]})
            assert list(request('GET', '/_alias/' + alias)) == [name]
            with TestClient(main.create_app(backend)) as client:
                assert client.get('/health/ready').status_code == 200
                for params, expected in [({'q': 'tea'}, ['10001', '10002']),
                    ({'q': 'blue tea'}, ['10001']), ({'q': 'blue cups'}, ['10001']), ({'q': '10002'}, ['10002']),
                    ({'q': 'tea', 'country': 'France'}, ['10001']),
                    ({'product_id': '10001', 'country': 'Spain'}, []),
                    ({'q': 'tea', 'offset': 1, 'limit': 1}, ['10002']),
                    ({'q': 'emerald vessels'}, ['AB123']), ({'q': 'amber'}, ['AB123']),
                    ({'q': 'ab123'}, ['AB123'])]:
                    response = client.get('/products', params=params)
                    assert response.status_code == 200, response.text
                    assert [h['product']['product_id'] for h in response.json()['items']] == expected
                assert client.get('/products/10001').json()['description'] == 'BLUE TEA CUP'
                assert client.get('/products/missing').status_code == 404
        finally:
            if created:
                # No wildcards: deleting this index also removes its unique alias.
                request('DELETE', '/' + name)
