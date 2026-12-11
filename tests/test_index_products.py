"""Snapshot projection and alias publication safety."""
import json
from unittest.mock import Mock

import pytest
from scripts import index_products as publisher
from test_ingest_retail import row, sample
from scripts.ingest_retail import sanitize_row


def write_sample(folder, records):
    folder.mkdir()
    payload, manifest = sample(records)
    (folder / 'transactions.jsonl').write_bytes(payload)
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    return folder


def test_projection_is_unique_and_description_tie_is_reproducible(tmp_path):
    records = [sanitize_row(row(Description=text, Country=country), 'Online Retail', n)
               for n, text, country in [(2, 'BLUE CUP', 'France'), (3, 'RED CUP', 'Spain')]]
    records += [sanitize_row(row(StockCode='10002'), 'Online Retail', 4)]
    folder = write_sample(tmp_path / 'sample', records)
    products, provenance = publisher.build_products([folder])
    assert len(products) == 2
    product = next(p for p in products if p['product_id'] == '85123A')
    assert product['description'] == max(records[:2], key=lambda r: r['id'])['document']['description']
    assert product['countries'] == ['France', 'Spain']
    assert product['sale_line_count'] == 2
    payload, manifest = sample(list(reversed(records)))
    (folder / 'transactions.jsonl').write_bytes(payload)
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    assert publisher.build_products([folder])[0] == products
    assert provenance[0]['month'] == '2011-01'


def test_projection_excludes_cancellations_adjustments_and_missing_description(tmp_path):
    updates = [{}, {'InvoiceNo': 'C536365', 'Quantity': -1}, {'UnitPrice': 0}, {'Description': None}]
    records = [sanitize_row(row(**update), 'Online Retail', n) for n, update in enumerate(updates, 2)]
    folder = write_sample(tmp_path / 'sample', records)
    assert publisher.build_products([folder])[0][0]['sale_line_count'] == 1


def test_latest_day_wins_over_row_id(tmp_path):
    from datetime import datetime
    records = [sanitize_row(row(Description='OLD'), 'Online Retail', 2),
               sanitize_row(row(Description='NEW', InvoiceDate=datetime(2011, 1, 5)), 'Online Retail', 3)]
    products, _ = publisher.build_products([write_sample(tmp_path / 'sample', records)])
    assert products[0]['description'] == 'NEW'
    assert products[0]['first_seen'] == '2011-01-04'
    assert products[0]['last_seen'] == '2011-01-05'


def test_invalid_duplicate_and_empty_samples_are_rejected(tmp_path):
    records = [sanitize_row(row(), 'Online Retail', 2)]
    folder = write_sample(tmp_path / 'sample', records)
    duplicate = write_sample(tmp_path / 'duplicate', records)
    with pytest.raises(ValueError, match='Duplicate sample month'):
        publisher.build_products([folder, duplicate])
    (folder / 'transactions.jsonl').write_bytes(b'corrupted')
    with pytest.raises(ValueError, match='checksum'):
        publisher.build_products([folder])
    with pytest.raises(ValueError, match='empty snapshot'):
        publisher.build_products([])


@pytest.mark.parametrize('failure', [None, 'bulk', 'count', 'refresh', 'foreign_alias'])
def test_alias_switch_only_after_complete_verified_snapshot(monkeypatch, failure):
    session = Mock()
    session.__enter__ = Mock(return_value=session)
    session.__exit__ = Mock(return_value=False)
    old = publisher.ALIAS + '-v1-old' if failure != 'foreign_alias' else 'unrelated-index'
    session.get.return_value.status_code = 200
    session.get.return_value.json.return_value = {old: {}}
    calls = []
    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        response = Mock()
        data = {}
        if url.endswith('/_bulk'):
            data = {'errors': failure == 'bulk', 'items': [{'index': {'status': 201}}]}
        if url.endswith('/_count'):
            data = {'count': 0 if failure == 'count' else 1}
        if url.endswith('/_refresh') and failure == 'refresh':
            response.raise_for_status.side_effect = RuntimeError('Refresh failed')
        response.json.return_value = data
        return response
    session.request.side_effect = request
    monkeypatch.setattr(publisher.requests, 'Session', lambda: session)
    if failure:
        with pytest.raises((ValueError, RuntimeError)):
            publisher.publish([{'product_id': '10001'}], [], 'http://127.0.0.1:19200')
        assert not any(url.endswith('/_aliases') for _, url, _ in calls)
    else:
        report = publisher.publish([{'product_id': '10001'}], [], 'http://127.0.0.1:19200')
        assert calls[-2][1].endswith('/_count')
        assert calls[-1][2]['json']['actions'] == [
            {'remove': {'index': old, 'alias': publisher.ALIAS}},
            {'add': {'index': report['index'], 'alias': publisher.ALIAS}}]
        assert report['previous_indices_retained'] == [old]
    assert not any(method == 'DELETE' for method, _, _ in calls)


def test_catalog_fields_are_derived_from_validated_descriptions(tmp_path):
    records = [sanitize_row(row(Description='BLUE COFFEE MUG'), 'Online Retail', 2)]
    product = publisher.build_products([write_sample(tmp_path / 'sample', records)])[0][0]
    assert product['title'] == 'BLUE COFFEE MUG'
    assert product['colors'] == ['blue']
    assert product['description_variants'] == ['BLUE COFFEE MUG']
    assert product['description_variant_count'] == 1
    assert product['catalog_source'] == 'historical_sales_projection'
    assert 'price' not in product and 'stock' not in product


def test_failed_evaluation_prevents_alias_switch(monkeypatch):
    from unittest.mock import MagicMock
    session = MagicMock()
    session.__enter__.return_value = session
    session.get.return_value.status_code = 404
    def request(method, url, **kwargs):
        response = Mock()
        response.json.return_value = (
            {'errors': False, 'items': [{'index': {'status': 201}}]} if url.endswith('/_bulk')
            else {'count': 1} if url.endswith('/_count') else {})
        return response
    session.request.side_effect = request
    monkeypatch.setattr(publisher.requests, 'Session', lambda: session)
    def reject(index, previous):
        raise ValueError('quality gate failed')
    with pytest.raises(ValueError, match='quality gate failed'):
        publisher.publish([{'product_id': '10001'}], [], 'http://127.0.0.1:19200', reject)
    assert not any(call.args[1].endswith('/_aliases') for call in session.request.call_args_list)
