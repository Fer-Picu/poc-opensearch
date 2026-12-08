import hashlib
import pytest
from scripts.ingest import sanitize, encode, read_sample, check_bulk, local_url


def product(**updates):
    p = {'parent_asin': 'B000000001', 'title': 'Appliance filter',
         'main_category': 'Appliances', 'categories': ['Filters'],
         'price': None, 'average_rating': 4.5, 'rating_number': 12}
    return p | updates


def test_private_fields_dropped_and_missing_price_preserved():
    result = sanitize(product(user_id='private', description=['private'], store='private'))
    assert result == product()
    assert result['price'] is None


@pytest.mark.parametrize('title', ['Contact name@example.com', 'Call +1 212-555-1234', 'See https://example.com'])
def test_contact_like_text_rejected(title):
    with pytest.raises(ValueError):
        sanitize(product(title=title))


@pytest.mark.parametrize('changes', [{'price': float('nan')}, {'price': -1}, {'average_rating': 6}, {'rating_number': 1.5}])
def test_invalid_numbers_rejected(changes):
    with pytest.raises(ValueError):
        sanitize(product(**changes))


def test_tampering_and_unapproved_fields_rejected():
    payload = encode([product()])
    manifest = {'record_count': 1, 'sha256': hashlib.sha256(payload).hexdigest()}
    assert read_sample(payload, manifest) == [product()]
    with pytest.raises(ValueError):
        read_sample(payload + b' ', manifest)
    altered = encode([product(user_id='private')])
    with pytest.raises(ValueError):
        read_sample(altered, dict(manifest, sha256=hashlib.sha256(altered).hexdigest()))


def test_bulk_http_success_is_not_item_success():
    check_bulk({'errors': False, 'items': [{'index': {'status': 201}}]}, 1)
    for result in [ {'errors': True, 'items': [{'index': {'status': 400}}]},
                    {'errors': False, 'items': []} ]:
        with pytest.raises(RuntimeError):
            check_bulk(result, 1)


@pytest.mark.parametrize('url', ['https://s3.amazonaws.com', 'http://example.com', 'http://secret@localhost:5000'])
def test_only_local_endpoints_allowed(url):
    with pytest.raises(ValueError):
        local_url(url)
