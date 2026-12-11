import pytest
from search_api.config import search_url
from scripts.ingest import local_url


@pytest.mark.parametrize('url', ['http://opensearch:9200', 'http://127.0.0.1:19200', 'https://search.example.com'])
def test_operator_can_configure_internal_service(url):
    assert search_url(url + '/') == url


@pytest.mark.parametrize('url', ['file:///tmp/x', 'http://', 'http://host:bad',
    'http://user:pass@host', 'http://host/index', 'http://host?q=x', 'http://host/#x',
    'http://host:0', 'http://bad host'])
def test_invalid_origins_rejected(url):
    with pytest.raises(ValueError):
        search_url(url)


def test_ingestion_still_rejects_nonlocal_destinations():
    with pytest.raises(ValueError):
        local_url('http://opensearch:9200')
