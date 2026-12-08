"""Bounded, local-only Amazon metadata -> Moto S3 -> OpenSearch pipeline."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from urllib.parse import urlparse

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
import requests

SOURCE = 'https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023/resolve/main/raw/meta_categories/meta_Appliances.jsonl'
BUCKET = 'catalog-lab'
KEY = 'samples/appliances/products.jsonl'
INDEX = 'amazon-products-v1'
FIELDS = {'parent_asin', 'title', 'main_category', 'categories', 'price', 'average_rating', 'rating_number'}
CONTACT = re.compile(r'@|https?://|www\.|\b(?:\+?\d[\s().-]*){9,}\b', re.I)
MAPPING = {'settings': {'number_of_shards': 1, 'number_of_replicas': 0}, 'mappings': {
    'dynamic': 'strict', 'properties': {
        'parent_asin': {'type': 'keyword'}, 'title': {'type': 'text'},
        'main_category': {'type': 'keyword'}, 'categories': {'type': 'keyword'},
        'price': {'type': 'double'}, 'average_rating': {'type': 'float'},
        'rating_number': {'type': 'long'}}}}


def clean_text(value, max_length):
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise ValueError('invalid_text')
    if CONTACT.search(value):
        raise ValueError('contact_like_text')
    return ' '.join(value.split())


def number(value, lower, upper=None, integer=False):
    if value is None or value == 'None' or value == '':
        return None
    if isinstance(value, bool):
        raise ValueError('invalid_number')
    try:
        n = float(value)
    except (ValueError, TypeError):
        raise ValueError('invalid_number') from None
    if not math.isfinite(n) or n < lower or (upper is not None and n > upper):
        raise ValueError('invalid_number')
    if integer and (not n.is_integer() or n > 2**53):
        raise ValueError('invalid_count')
    return int(n) if integer else n


def sanitize(raw):
    if not isinstance(raw, dict):
        raise ValueError('invalid_record')
    asin = raw.get('parent_asin')
    if not isinstance(asin, str) or not re.fullmatch(r'[A-Z0-9]{10}', asin):
        raise ValueError('invalid_id')
    categories = raw.get('categories') or []
    if not isinstance(categories, list) or len(categories) > 30:
        raise ValueError('invalid_categories')
    return {
        'parent_asin': asin, 'title': clean_text(raw.get('title'), 1000),
        'main_category': clean_text(raw.get('main_category') or 'Unknown', 100),
        'categories': [clean_text(c, 150) for c in categories],
        'price': number(raw.get('price'), 0),
        'average_rating': number(raw.get('average_rating'), 0, 5),
        'rating_number': number(raw.get('rating_number'), 0, integer=True),
    }


def encode(docs):
    return ''.join(json.dumps(d, ensure_ascii=False, allow_nan=False) + '\n' for d in docs).encode()


def prepare(folder, limit):
    docs, rejected, seen = [], Counter(), set()
    scanned = 0
    # Stream only a bounded prefix. Do not write unfiltered source records to disk.
    with requests.get(SOURCE, stream=True, timeout=(15, 60)) as response:
        response.raise_for_status()
        for line in response.iter_lines(chunk_size=65536):
            if not line:
                continue
            scanned += 1
            try:
                doc = sanitize(json.loads(line))
                if doc['parent_asin'] in seen:
                    rejected['duplicate_id'] += 1
                else:
                    seen.add(doc['parent_asin'])
                    docs.append(doc)
            except (ValueError, TypeError):
                # Never log raw records or rejected values.
                rejected['invalid_or_contact_like'] += 1
            if len(docs) >= limit or scanned >= limit * 10:
                break
    if len(docs) != limit:
        raise RuntimeError('Insufficient accepted records; no sample saved')
    payload = encode(docs)
    manifest = {
        'source_url': SOURCE, 'retrieved_at': datetime.now(timezone.utc).isoformat(),
        'category': 'Appliances', 'selection': 'first accepted unique records; not representative',
        'record_count': len(docs), 'scanned': scanned, 'rejected': dict(rejected),
        'sha256': hashlib.sha256(payload).hexdigest(), 'fields': sorted(FIELDS),
        'missing_price': sum(d['price'] is None for d in docs),
        'privacy': 'Product field allowlist and contact-pattern filter; no reviewer data, descriptions or store fields. Not a general PII guarantee.',
    }
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'products.jsonl').write_bytes(payload)
    (folder / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps(manifest, indent=2))


def local_url(value):
    u = urlparse(value)
    if u.scheme != 'http' or u.hostname not in {'localhost', '127.0.0.1'} or u.username or u.password or u.query or u.fragment or u.path not in {'', '/'}:
        raise ValueError('Only HTTP loopback endpoints are allowed')
    return value.rstrip('/')


def read_sample(payload, manifest):
    if hashlib.sha256(payload).hexdigest() != manifest['sha256']:
        raise ValueError('Sample checksum mismatch')
    docs = [json.loads(line) for line in payload.splitlines() if line]
    if len(docs) != manifest['record_count'] or not docs:
        raise ValueError('Sample count mismatch')
    for doc in docs:
        if set(doc) != FIELDS or sanitize(doc) != doc:
            raise ValueError('Unexpected or invalid sample fields')
    if len({d['parent_asin'] for d in docs}) != len(docs):
        raise ValueError('Duplicate document IDs')
    return docs


def check_bulk(result, expected):
    items = result.get('items', [])
    if len(items) != expected or result.get('errors') or any(
        item.get('index', {}).get('status') not in {200, 201} or item.get('index', {}).get('error')
        for item in items
    ):
        raise RuntimeError('Bulk item failure; rerun safely after diagnosis. Raw responses suppressed.')


def load(folder, s3_url, search_url):
    s3_url, search_url = local_url(s3_url), local_url(search_url)
    payload = (folder / 'products.jsonl').read_bytes()
    manifest = json.loads((folder / 'manifest.json').read_text())
    read_sample(payload, manifest)
    # Explicit dummy credentials prevent loading real credentials from profiles/IMDS.
    s3 = boto3.client('s3', endpoint_url=s3_url, region_name='us-east-1',
        aws_access_key_id='local-lab-only', aws_secret_access_key='local-lab-only',
        aws_session_token='local-lab-only',
        config=Config(s3={'addressing_style': 'path'}, retries={'max_attempts': 3}, connect_timeout=10, read_timeout=30, proxies={}))
    try:
        s3.head_bucket(Bucket=BUCKET)
    except ClientError as error:
        if error.response['ResponseMetadata']['HTTPStatusCode'] != 404:
            raise
        s3.create_bucket(Bucket=BUCKET)
    s3.put_public_access_block(Bucket=BUCKET, PublicAccessBlockConfiguration={
        'BlockPublicAcls': True, 'IgnorePublicAcls': True,
        'BlockPublicPolicy': True, 'RestrictPublicBuckets': True})
    probe = b'local synthetic storage test\n'
    s3.put_object(Bucket=BUCKET, Key='_probe', Body=probe)
    assert s3.get_object(Bucket=BUCKET, Key='_probe')['Body'].read() == probe
    s3.delete_object(Bucket=BUCKET, Key='_probe')
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=payload, ContentType='application/x-ndjson')
    s3.put_object(Bucket=BUCKET, Key=KEY + '.manifest.json', Body=json.dumps(manifest).encode(), ContentType='application/json')
    stored = s3.get_object(Bucket=BUCKET, Key=KEY)['Body'].read()
    stored_manifest = json.loads(s3.get_object(Bucket=BUCKET, Key=KEY + '.manifest.json')['Body'].read())
    docs = read_sample(stored, stored_manifest)
    session = requests.Session()
    session.trust_env = False

    def api(method, path, **kwargs):
        r = session.request(method, search_url + path, timeout=60, **kwargs)
        r.raise_for_status()
        return r.json()

    exists = session.head(search_url + '/' + INDEX, timeout=15)
    if exists.status_code == 404:
        api('PUT', '/' + INDEX, json=MAPPING)
    else:
        exists.raise_for_status()
        mapping = api('GET', '/' + INDEX + '/_mapping')[INDEX]['mappings']
        if mapping != MAPPING['mappings']:
            raise ValueError('Existing index mapping differs; refusing to mutate it')
    for offset in range(0, len(docs), 100):
        batch = docs[offset:offset + 100]
        lines = []
        for doc in batch:
            lines.extend([{'index': {'_index': INDEX, '_id': doc['parent_asin']}}, doc])
        check_bulk(api('POST', '/_bulk', data=encode(lines), headers={'Content-Type': 'application/x-ndjson'}), len(batch))
    api('POST', '/' + INDEX + '/_refresh')
    count = api('GET', '/' + INDEX + '/_count')['count']
    if count != len(docs):
        raise RuntimeError('Index count differs from sample; existing extra documents may be present')
    print(json.dumps({'bucket': BUCKET, 'key': KEY, 'sha256_verified': True,
        'indexed': len(docs), 'index_count': count, 'index': INDEX}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'load'])
    parser.add_argument('--folder', type=Path, default=Path('data/appliances'))
    parser.add_argument('--limit', type=int, default=1000)
    parser.add_argument('--s3-url', default='http://127.0.0.1:15000')
    parser.add_argument('--search-url', default='http://127.0.0.1:19200')
    args = parser.parse_args()
    if not 1 <= args.limit <= 1000:
        parser.error('limit must be between 1 and 1000')
    if args.action == 'prepare':
        prepare(args.folder, args.limit)
    else:
        load(args.folder, args.s3_url, args.search_url)


if __name__ == '__main__':
    main()
