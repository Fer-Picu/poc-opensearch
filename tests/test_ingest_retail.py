from copy import deepcopy
from datetime import datetime
import json
import pytest
from scripts.ingest_retail import (SOURCE_SHA, digest, encode, month_bounds,
    sanitize_row, totals, validate_sample, mapping_for)


def row(**overrides):
    return {'InvoiceNo': 536365, 'StockCode': '85123A',
            'Description': 'WHITE HANGING HEART T-LIGHT HOLDER',
            'Quantity': 6, 'InvoiceDate': datetime(2011, 1, 4, 10, 5),
            'UnitPrice': 2.55, 'Country': 'United Kingdom',
            'CustomerID': 'private-customer'} | overrides


def sample(records):
    payload = encode(records)
    manifest = {'dataset': 'online-retail', 'transform_version': 1,
                'source_sha256': SOURCE_SHA, 'month': '2011-01',
                'record_count': len(records), 'sha256': digest(payload),
                'totals': totals(records)}
    return payload, manifest


def test_customer_and_original_invoice_not_retained():
    record = sanitize_row(row(), 'Online Retail', 2)
    serialized = json.dumps(record)
    assert 'CustomerID' not in serialized and 'private-customer' not in serialized
    assert '536365' not in serialized
    assert record['document']['invoice_date'] == '2011-01-04'
    assert record['document']['line_amount_gbp'] == 15.3


def test_idempotent_row_ids_preserve_distinct_lines():
    a = sanitize_row(row(), 'Online Retail', 2)
    assert a == sanitize_row(row(), 'Online Retail', 2)
    b = sanitize_row(row(), 'Online Retail', 3)
    assert a['document'] == b['document'] and a['id'] != b['id']
    assert len(validate_sample(*sample([a, b]))) == 2


def test_cancellation_keeps_negative_quantity_and_amount():
    d = sanitize_row(row(InvoiceNo='C536365', Quantity=-2), 'Online Retail', 2)['document']
    assert (d['line_type'], d['quantity'], d['line_amount_gbp']) == ('cancellation', -2, -5.1)


@pytest.mark.parametrize('updates,flag', [
    ({'Quantity': -2}, None), ({'UnitPrice': 0}, 'zero_price'),
    ({'UnitPrice': -1}, 'negative_price'), ({'StockCode': 'POST'}, 'nonstandard_product_code'),
    ({'StockCode': 'gift_0001_30'}, 'nonstandard_product_code'),
])
def test_adjustments_are_not_silently_counted_as_sales(updates, flag):
    d = sanitize_row(row(**updates), 'Online Retail', 2)['document']
    assert d['line_type'] == 'adjustment'
    if flag:
        assert flag in d['quality_flags']


@pytest.mark.parametrize('text', [None, 'Email person@example.com', 'Phone +1 212-555-1234'])
def test_description_removed_without_losing_valid_transaction(text):
    d = sanitize_row(row(Description=text), 'Online Retail', 2)['document']
    assert d['description'] is None
    assert d['quantity'] == 6 and d['quality_flags']


def test_date_boundaries_and_partial_month_rejected():
    assert month_bounds('2011-01') == (datetime(2011, 1, 1), datetime(2011, 2, 1))
    with pytest.raises(ValueError):
        month_bounds('2011-12')
    with pytest.raises(ValueError):
        month_bounds('2011-1')


def test_invalid_price_precision_and_quantities_rejected():
    for updates in [{'UnitPrice': float('nan')}, {'UnitPrice': 0.1234}, {'Quantity': True}, {'Quantity': 1.5}]:
        with pytest.raises(ValueError):
            sanitize_row(row(**updates), 'Online Retail', 2)


def test_duplicate_ids_and_extra_fields_blocked_even_with_new_checksum():
    a = sanitize_row(row(), 'Online Retail', 2)
    with pytest.raises(ValueError):
        validate_sample(*sample([a, a]))
    a['document']['CustomerID'] = 'private'
    with pytest.raises(ValueError):
        validate_sample(*sample([a]))


def test_checksum_amount_date_and_totals_validation():
    a = sanitize_row(row(), 'Online Retail', 2)
    payload, manifest = sample([a])
    assert validate_sample(payload, manifest) == [a]
    with pytest.raises(ValueError):
        validate_sample(payload + b' ', manifest)
    for change in [{'invoice_date': '2011-02-01'}, {'line_amount_gbp': 500}, {'quantity': '6'}]:
        altered = deepcopy(a); altered['document'].update(change)
        changed_payload = encode([altered]); changed_manifest = dict(manifest, sha256=digest(changed_payload))
        with pytest.raises(ValueError):
            validate_sample(changed_payload, changed_manifest)
    with pytest.raises(ValueError):
        validate_sample(payload, dict(manifest, totals={}))


def test_existing_index_contract_changes_with_source_sample():
    a = sanitize_row(row(), 'Online Retail', 2)
    _, manifest = sample([a])
    mapping = mapping_for(manifest)
    assert mapping['mappings']['dynamic'] == 'strict'
    assert mapping['settings'] == {'number_of_shards': 1, 'number_of_replicas': 0}
    assert mapping != mapping_for(dict(manifest, sha256='different'))


def test_multiple_months_preserve_registry_and_refuse_changed_samples():
    _, january = sample([sanitize_row(row(), 'Online Retail', 2)])
    february = dict(january, month='2011-02', sha256='b' * 64)
    first = mapping_for(january)['mappings']
    merged = mapping_for(february, first)['mappings']
    assert merged['_meta']['months'] == {'2011-01': january['sha256'], '2011-02': 'b' * 64}
    assert mapping_for(january, merged)['mappings'] == merged
    with pytest.raises(ValueError, match='Month sample differs'):
        mapping_for(dict(january, sha256='c' * 64), merged)
    with pytest.raises(ValueError, match='provenance'):
        mapping_for(dict(february, source_sha256='d' * 64), merged)


def test_legacy_metadata_migration_preserves_january():
    _, january = sample([sanitize_row(row(), 'Online Retail', 2)])
    legacy = mapping_for(january)['mappings']
    legacy['_meta'] = {k: january[k] for k in
                      ['dataset', 'transform_version', 'source_sha256', 'month', 'sha256']}
    merged = mapping_for(dict(january, month='2011-02', sha256='b' * 64), legacy)
    assert merged['mappings']['_meta']['months']['2011-01'] == january['sha256']
    legacy['properties'] = {}
    with pytest.raises(ValueError, match='schema'):
        mapping_for(january, legacy)


def test_month_query_excludes_adjacent_months():
    from scripts.ingest_retail import month_query
    assert month_query('2011-06') == {'range': {'invoice_date': {
        'gte': '2011-06-01', 'lt': '2011-07-01'}}}
