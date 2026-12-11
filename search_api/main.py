"""Read-only search API. Run locally with uvicorn search_api.main:app."""
from contextlib import asynccontextmanager
import os
import logging
from time import perf_counter
from typing import Annotated
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field

from search_api.config import ALIAS, search_url

logger = logging.getLogger("search_api")


class Product(BaseModel):
    product_id: str
    description: str
    countries: list[str]
    first_seen: str
    last_seen: str
    sale_line_count: int
    title: str | None = None
    description_variants: list[str] = Field(default_factory=list)
    colors: list[str] = Field(default_factory=list)
    description_variant_count: int | None = None
    catalog_source: str | None = None
    colors_source: str | None = None


class Hit(BaseModel):
    product: Product
    score: float | None


class SearchResult(BaseModel):
    total: int
    offset: int
    limit: int
    took_ms: int
    items: list[Hit]


def build_query(q, country, product_id, offset, limit):
    filters = []
    if country:
        filters.append({'term': {'countries': country}})
    if product_id:
        filters.append({'term': {'product_id': product_id}})
    query = {'bool': {'filter': filters}}
    if q:
        query['bool'].update({
            'should': [
                {'term': {'product_id': {'value': q, 'boost': 20}}},
                {'term': {'product_id.folded': {'value': q.lower(), 'boost': 10}}},
                {'multi_match': {'query': q, 'type': 'best_fields',
                    'fields': ['title^4', 'title.literal^2', 'description_variants^2', 'colors.text'],
                    'operator': 'and', 'tie_breaker': 0.1}},
                # Allows API rollback/rolling upgrades while a v1 alias is still active.
                {'match': {'description': {'query': q, 'operator': 'and', 'boost': 0.5}}},
            ], 'minimum_should_match': 1,
        })
    return {'query': query, 'from': offset, 'size': limit,
            'track_total_hits': True, 'timeout': '2s',
            'sort': [{'_score': 'desc'}, {'product_id': 'asc'}]}


def create_app(client=None):
    @asynccontextmanager
    async def lifespan(app):
        url = search_url(os.getenv('OPENSEARCH_URL', 'http://127.0.0.1:19200'))
        app.state.search = client or httpx.Client(
            base_url=url, timeout=httpx.Timeout(5, connect=2), trust_env=False)
        try:
            yield
        finally:
            if client is None:
                app.state.search.close()

    app = FastAPI(title='Online Retail Product Search', version=os.getenv('APP_VERSION', 'dev'),
                  description='Search a historical product projection. Countries indicate '
                  'observed sales, not stock or delivery availability. Local demo only.',
                  lifespan=lifespan)

    @app.middleware('http')
    async def request_log(request, call_next):
        start = perf_counter()
        response = await call_next(request)
        route = request.scope.get('route')
        logger.info('route=%s status=%s duration_ms=%.1f',
                    getattr(route, 'path', 'unmatched'), response.status_code,
                    (perf_counter() - start) * 1000)
        return response

    @app.get('/version')
    def version():
        return {'version': app.version}

    def upstream(request, method, path, *, missing_product=False, **kwargs):
        try:
            response = request.app.state.search.request(method, path, **kwargs)
            if response.status_code == 404 and missing_product:
                data = response.json()
                if data.get('found') is False:
                    raise HTTPException(404, 'Product not found')
            response.raise_for_status()
            data = response.json()
            if data.get('timed_out') or data.get('_shards', {}).get('failed', 0):
                raise HTTPException(503, 'Search temporarily unavailable')
            return data
        except (httpx.HTTPError, ValueError):
            # Do not expose cluster URLs, backend errors or stack traces to clients.
            raise HTTPException(503, 'Search temporarily unavailable') from None

    @app.get('/health/live')
    def live():
        return {'status': 'ok'}

    @app.get('/health/ready')
    def ready(request: Request):
        upstream(request, 'POST', f'/{ALIAS}/_search',
                 params={'allow_partial_search_results': 'false'},
                 json={'size': 0, 'timeout': '2s'})
        return {'status': 'ready'}

    @app.get('/products', response_model=SearchResult)
    def products(
        request: Request,
        q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        country: Annotated[str | None, Query(min_length=1, max_length=80,
            description='Exact historical country name, e.g. United Kingdom')] = None,
        product_id: Annotated[str | None, Query(pattern=r'^[A-Za-z0-9_ -]{1,30}$')] = None,
        offset: Annotated[int, Query(ge=0, le=999)] = 0,
        limit: Annotated[int, Query(ge=1, le=50)] = 10,
    ):
        if offset + limit > 1000:
            raise HTTPException(422, 'Only the first 1000 results are available; refine your search')
        if q is not None:
            q = q.strip()
            if not q:
                raise HTTPException(422, 'Query must contain non-whitespace characters')
        result = upstream(request, 'POST', f'/{ALIAS}/_search',
                          params={'allow_partial_search_results': 'false'},
                          json=build_query(q, country, product_id, offset, limit))
        return {'total': result['hits']['total']['value'], 'offset': offset,
                'limit': limit, 'took_ms': result['took'],
                'items': [{'product': h['_source'], 'score': h.get('_score')}
                          for h in result['hits']['hits']]}

    @app.get('/products/{product_id}', response_model=Product)
    def product(request: Request, product_id: str):
        if len(product_id) > 30:
            raise HTTPException(404, 'Product not found')
        result = upstream(request, 'GET', f'/{ALIAS}/_doc/{quote(product_id, safe="")}',
                          missing_product=True)
        return result['_source']

    return app


app = create_app()
