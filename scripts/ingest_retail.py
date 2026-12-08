"""Pinned UCI Online Retail month -> local Moto S3 -> OpenSearch invoice lines.

Run from the repository root: python -m scripts.ingest_retail prepare|load.
The XLSX is read in memory; CustomerID and original invoice numbers are not saved.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import re

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from openpyxl import load_workbook
import requests

from scripts.ingest import CONTACT, check_bulk, encode, local_url

REVISION = 'b897d2684782baeffe51df8a1036fdce75c8ea45'
SOURCE = f'https://huggingface.co/datasets/michaelmallari/online-retail/resolve/{REVISION}/online-retail.xlsx'
SOURCE_SHA = '43465a06f2ccf7c8b5bd2892bc7defb52f97487934fe93b16ae4c3936424676d'
HEADERS = ('InvoiceNo', 'StockCode', 'Description', 'Quantity', 'InvoiceDate', 'UnitPrice', 'CustomerID', 'Country')
INDEX = 'online-retail-transactions-v1'
BUCKET = 'catalog-lab'
MAPPING_PATH = Path(__file__).resolve().parents[1] / 'opensearch/online-retail-transactions-v1.json'
BASE_MAPPING = json.loads(MAPPING_PATH.read_text())
SCHEMA = BASE_MAPPING['mappings']['properties']

FLAGS = {'missing_description', 'contact_like_description', 'nonstandard_product_code',
         'zero_price', 'negative_price', 'zero_quantity', 'cancellation_nonnegative_quantity',
         'repeated_line'}


def product_category(product, description):
    """Analytical family; Online Retail has no native category column."""
    code = product.upper()
    text = (description or '').upper()
    if code.startswith('POST') or 'POSTAGE' in text or 'CARRIAGE' in text:
        return 'shipping'
    if code in {'DOT', 'BANK CHARGES', 'M'} or 'CHARGE' in text or 'FEE' in text:
        return 'fees'
    if code.startswith('D') or 'DISCOUNT' in text:
        return 'discounts'
    if code.startswith('C2') or 'GIFT' in text:
        return 'gifts'
    if code.startswith('S') and 'SAMPLES' in text:
        return 'samples'
    return 'merchandise'


def digest(value):
    return hashlib.sha256(value).hexdigest()


def month_bounds(month):
    if not re.fullmatch(r'\d{4}-\d{2}', month):
        raise ValueError('Month must be YYYY-MM')
    start = datetime.strptime(month, '%Y-%m')
    if not '2010-12' <= month <= '2011-11':
        raise ValueError('Choose a complete source month: 2010-12 through 2011-11')
    end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return start, end


def numeric(value, integer=False):
    if isinstance(value, bool) or value is None:
        raise ValueError('invalid_number')
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        raise ValueError('invalid_number') from None
    if not n.is_finite() or abs(n) > 1_000_000_000:
        raise ValueError('invalid_number')
    if integer and n != n.to_integral_value():
        raise ValueError('noninteger_quantity')
    if not integer and n * 1000 != (n * 1000).to_integral_value():
        raise ValueError('unsupported_price_precision')
    return int(n) if integer else n


def safe_text(value, max_length):
    if not isinstance(value, str) or not value.strip() or len(value) > max_length or CONTACT.search(value):
        raise ValueError('invalid_text')
    return ' '.join(value.split())


def sanitize_row(raw, sheet, row_number):
    """One retained source row = one document, including repeated business lines."""
    invoice = str(raw['InvoiceNo']).strip().upper()
    if not re.fullmatch(r'[CA]?\d{6}', invoice):
        raise ValueError('invalid_invoice')
    product = str(raw['StockCode']).strip()
    if not re.fullmatch(r'[A-Za-z0-9_ -]{1,30}', product):
        raise ValueError('invalid_product_code')
    date = raw['InvoiceDate']
    if not isinstance(date, datetime) or date.tzinfo is not None:
        raise ValueError('invalid_date')
    quantity = numeric(raw['Quantity'], integer=True)
    price = numeric(raw['UnitPrice'])
    amount = price * quantity
    if abs(amount * 1000) > 2**53:
        raise ValueError('amount_out_of_range')
    flags = []
    if raw['Description'] is None or raw['Description'] == '':
        description = None
        flags.append('missing_description')
    else:
        try:
            description = safe_text(raw['Description'], 1000)
        except ValueError:
            description = None
            flags.append('contact_like_description')
    if not re.fullmatch(r'\d{5}[A-Za-z]{0,2}', product):
        flags.append('nonstandard_product_code')
    if price == 0:
        flags.append('zero_price')
    if price < 0:
        flags.append('negative_price')
    if quantity == 0:
        flags.append('zero_quantity')
    if invoice.startswith('C'):
        kind = 'cancellation'
        if quantity >= 0:
            flags.append('cancellation_nonnegative_quantity')
    elif quantity <= 0 or price <= 0 or invoice.startswith('A') or 'nonstandard_product_code' in flags:
        kind = 'adjustment'
    else:
        kind = 'sale'
    doc = {
        'invoice_id': digest(('online-retail:' + invoice).encode()),
        # Date only: source provides no timezone, so do not invent a UTC instant.
        'invoice_date': date.date().isoformat(), 'product_id': product,
        'description': description, 'country': safe_text(raw['Country'], 80),
        'product_category': product_category(product, description),
        'quantity': quantity, 'unit_price_gbp': float(price),
        'line_amount_gbp': float(amount), 'line_type': kind,
        'quality_flags': sorted(flags),
    }
    return {'id': digest(f'{SOURCE_SHA}:{sheet}:{row_number}'.encode()), 'document': doc}


def totals(records):
    groups = {}
    for record in records:
        d = record['document']
        group = groups.setdefault(d['line_type'], {'count': 0, 'quantity': 0, 'amount_milli_gbp': 0})
        group['count'] += 1
        group['quantity'] += d['quantity']
        group['amount_milli_gbp'] += int(Decimal(str(d['line_amount_gbp'])) * 1000)
    return groups


def prepare(folder, month):
    start, end = month_bounds(month)
    content = io.BytesIO()
    with requests.get(SOURCE, stream=True, timeout=(15, 90)) as response:
        response.raise_for_status()
        for chunk in response.iter_content(65536):
            if content.tell() + len(chunk) > 30 * 1024 * 1024:
                raise ValueError('Source exceeds download bound')
            content.write(chunk)
    if digest(content.getvalue()) != SOURCE_SHA:
        raise ValueError('Pinned source checksum mismatch')
    content.seek(0)
    workbook = load_workbook(content, read_only=True, data_only=True)
    records, rejected, flag_counts, seen = [], Counter(), Counter(), set()
    scanned = selected = 0
    try:
        if len(workbook.worksheets) != 1:
            raise ValueError('Unexpected workbook layout')
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)
        if tuple(next(rows)) != HEADERS:
            raise ValueError('Unexpected source headers')
        for row_number, values in enumerate(rows, start=2):
            scanned += 1
            # CustomerID is not included in the projection used by the importer.
            raw = {k: v for k, v in zip(HEADERS, values) if k != 'CustomerID'}
            date = raw['InvoiceDate']
            if not isinstance(date, datetime):
                raise ValueError('Cannot assign a source row to a month')
            if not start <= date < end:
                continue
            selected += 1
            try:
                record = sanitize_row(raw, sheet.title, row_number)
            except ValueError as error:
                rejected[str(error)] += 1
                continue
            fingerprint = digest(encode([record['document']]))
            if fingerprint in seen:
                record['document']['quality_flags'].append('repeated_line')
                record['document']['quality_flags'].sort()
            seen.add(fingerprint)
            flag_counts.update(record['document']['quality_flags'])
            records.append(record)
    finally:
        workbook.close()
        content.close()
    if not records:
        raise ValueError('No valid rows in selected month')
    payload = encode(records)
    manifest = {
        'dataset': 'online-retail', 'transform_version': 1, 'source_url': SOURCE,
        'source_revision': REVISION, 'source_sha256': SOURCE_SHA,
        'attribution': 'Chen, D. (2015). Online Retail. UCI. https://doi.org/10.24432/C5BW33',
        'license': 'CC-BY-4.0', 'month': month,
        'retrieved_at': datetime.now(timezone.utc).isoformat(),
        'scanned': scanned, 'selected': selected, 'record_count': len(records),
        'rejected': dict(rejected), 'quality_flags': dict(flag_counts),
        'sha256': digest(payload), 'totals': totals(records),
        'fields': sorted(SCHEMA),
        'privacy': 'No CustomerID or raw invoice numbers. XLSX never written to disk. Invoice hash is pseudonymous, not an anonymity guarantee. Text-pattern filtering is not a full PII audit.',
    }
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'transactions.jsonl').write_bytes(payload)
    (folder / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps(manifest, indent=2))


def validate_sample(payload, manifest):
    if (manifest.get('dataset') != 'online-retail' or manifest.get('transform_version') != 1
            or manifest.get('source_sha256') != SOURCE_SHA or digest(payload) != manifest['sha256']):
        raise ValueError('Sample provenance or checksum mismatch')
    month_bounds(manifest['month'])
    records = [json.loads(line) for line in payload.splitlines() if line]
    if not records or len(records) != manifest['record_count']:
        raise ValueError('Sample count mismatch')
    ids = set()
    for record in records:
        if set(record) != {'id', 'document'} or not re.fullmatch(r'[a-f0-9]{64}', record['id']) or record['id'] in ids:
            raise ValueError('Invalid or duplicate document ID')
        ids.add(record['id'])
        d = record['document']
        if set(d) != set(SCHEMA) or not re.fullmatch(r'[a-f0-9]{64}', d['invoice_id']):
            raise ValueError('Unexpected fields or invoice identifier')
        date = datetime.strptime(d['invoice_date'], '%Y-%m-%d')
        if date.strftime('%Y-%m') != manifest['month']:
            raise ValueError('Date outside sample month')
        if type(d['quantity']) is not int or type(d['unit_price_gbp']) not in {int, float} or type(d['line_amount_gbp']) not in {int, float}:
            raise ValueError('Unexpected numeric types')
        numeric(d['quantity'], integer=True)
        p = numeric(d['unit_price_gbp'])
        amount = Decimal(str(d['line_amount_gbp']))
        if not amount.is_finite() or amount != p * d['quantity'] or abs(amount * 1000) > 2**53:
            raise ValueError('Amount does not reconcile')
        if not re.fullmatch(r'[A-Za-z0-9_ -]{1,30}', d['product_id']):
            raise ValueError('Invalid product identifier')
        if safe_text(d['country'], 80) != d['country']:
            raise ValueError('Invalid country')
        if d['description'] is not None and safe_text(d['description'], 1000) != d['description']:
            raise ValueError('Invalid description')
        if d['line_type'] not in {'sale', 'cancellation', 'adjustment'} or not isinstance(d['quality_flags'], list) or set(d['quality_flags']) - FLAGS:
            raise ValueError('Invalid classification')
    if totals(records) != manifest['totals']:
        raise ValueError('Sample totals mismatch')
    return records


def mapping_for(manifest, existing=None):
    """Reserve a month checksum before writing; allow only identical replays.

    Also migrate the original single-month metadata without deleting documents.
    Loads must run sequentially: the metadata registry is not a distributed lock.
    """
    provenance = {k: manifest[k] for k in
                  ['dataset', 'transform_version', 'source_sha256']}
    months = {}
    if existing is not None:
        if {k: v for k, v in existing.items() if k != '_meta'} != {
                'dynamic': 'strict', 'properties': SCHEMA}:
            raise ValueError('Index schema differs; refusing to overwrite')
        meta = existing.get('_meta', {})
        if {k: meta.get(k) for k in provenance} != provenance:
            raise ValueError('Index provenance differs; refusing to overwrite')
        if set(meta) == set(provenance) | {'month', 'sha256'}:
            months = {meta['month']: meta['sha256']}
        elif set(meta) == set(provenance) | {'months'} and isinstance(meta['months'], dict):
            months = dict(meta['months'])
        else:
            raise ValueError('Unrecognized index metadata')
        for month, checksum in months.items():
            month_bounds(month)
            if not isinstance(checksum, str) or not re.fullmatch(r'[a-f0-9]{64}', checksum):
                raise ValueError('Invalid registered sample checksum')
    month = manifest['month']
    if month in months and months[month] != manifest['sha256']:
        raise ValueError('Month sample differs; refusing to overwrite')
    months[month] = manifest['sha256']
    return {'settings': BASE_MAPPING['settings'], 'mappings': {
        'dynamic': 'strict', '_meta': dict(provenance, months=months),
        'properties': SCHEMA}}


def month_query(month):
    start, end = month_bounds(month)
    return {'range': {'invoice_date': {
        'gte': start.date().isoformat(), 'lt': end.date().isoformat()}}}


def load(folder, s3_url, search_url):
    s3_url, search_url = local_url(s3_url), local_url(search_url)
    payload = (folder / 'transactions.jsonl').read_bytes()
    manifest = json.loads((folder / 'manifest.json').read_text())
    validate_sample(payload, manifest)
    s3 = boto3.client('s3', endpoint_url=s3_url, region_name='us-east-1',
        aws_access_key_id='local-lab-only', aws_secret_access_key='local-lab-only',
        aws_session_token='local-lab-only', config=Config(s3={'addressing_style': 'path'},
        proxies={}, connect_timeout=10, read_timeout=30, retries={'max_attempts': 3}))
    try:
        s3.head_bucket(Bucket=BUCKET)
    except ClientError as error:
        if error.response['ResponseMetadata']['HTTPStatusCode'] != 404:
            raise
        s3.create_bucket(Bucket=BUCKET)
    s3.put_public_access_block(Bucket=BUCKET, PublicAccessBlockConfiguration={
        'BlockPublicAcls': True, 'IgnorePublicAcls': True,
        'BlockPublicPolicy': True, 'RestrictPublicBuckets': True})
    key = f"samples/online-retail/{manifest['month']}/transactions.jsonl"
    s3.put_object(Bucket=BUCKET, Key=key, Body=payload, ContentType='application/x-ndjson')
    s3.put_object(Bucket=BUCKET, Key=key + '.manifest.json', Body=json.dumps(manifest).encode(), ContentType='application/json')
    stored_manifest = json.loads(s3.get_object(Bucket=BUCKET, Key=key + '.manifest.json')['Body'].read())
    if stored_manifest != manifest:
        raise ValueError('S3 manifest differs from local manifest')
    records = validate_sample(s3.get_object(Bucket=BUCKET, Key=key)['Body'].read(), stored_manifest)
    session = requests.Session()
    session.trust_env = False

    def api(method, path, **kwargs):
        response = session.request(method, search_url + path, timeout=60, **kwargs)
        response.raise_for_status()
        return response.json()

    expected_mapping = mapping_for(manifest)
    exists = session.head(search_url + '/' + INDEX, timeout=15)
    if exists.status_code == 404:
        api('PUT', '/' + INDEX, json=expected_mapping)
    else:
        exists.raise_for_status()
        existing = api('GET', '/' + INDEX + '/_mapping')[INDEX]['mappings']
        expected_mapping = mapping_for(manifest, existing)
        api('PUT', '/' + INDEX + '/_mapping',
            json={'_meta': expected_mapping['mappings']['_meta']})
    for offset in range(0, len(records), 500):
        batch = records[offset:offset + 500]
        lines = []
        for record in batch:
            lines.extend([{'index': {'_index': INDEX, '_id': record['id']}}, record['document']])
        check_bulk(api('POST', '/_bulk', data=encode(lines), headers={'Content-Type': 'application/x-ndjson'}), len(batch))
    api('POST', '/' + INDEX + '/_refresh')
    # Compare every document, not only the total count.
    checked = 0
    for offset in range(0, len(records), 500):
        batch = records[offset:offset + 500]
        actual = api('POST', '/' + INDEX + '/_mget', json={'ids': [r['id'] for r in batch]})['docs']
        if len(actual) != len(batch) or any(not got.get('found') or got['_id'] != want['id'] or got['_source'] != want['document'] for got, want in zip(actual, batch)):
            raise RuntimeError('Indexed documents differ from the filtered source')
        checked += len(actual)
    query = month_query(manifest['month'])
    count = api('POST', '/' + INDEX + '/_count', json={'query': query})['count']
    if count != checked:
        raise RuntimeError('Month contains additional or missing documents')
    aggregations = api('POST', '/' + INDEX + '/_search', json={
        'size': 0, 'query': query, 'aggs': {'types': {'terms': {'field': 'line_type', 'size': 3},
            'aggs': {'quantity': {'sum': {'field': 'quantity'}},
                     'amount': {'sum': {'field': 'line_amount_gbp'}}}}}})['aggregations']['types']['buckets']
    actual_totals = {b['key']: {'count': b['doc_count'], 'quantity': int(b['quantity']['value']),
        'amount_milli_gbp': round(b['amount']['value'] * 1000)} for b in aggregations}
    if actual_totals != manifest['totals']:
        raise RuntimeError('OpenSearch aggregate totals differ from source totals')
    report = {'index': INDEX, 'month': manifest['month'], 'count': count,
              'verified_documents': checked, 's3_key': key, 'totals': manifest['totals']}
    (folder / 'load-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'load'])
    parser.add_argument('--month', default='2011-01')
    parser.add_argument('--folder', type=Path)
    parser.add_argument('--s3-url', default='http://127.0.0.1:15000')
    parser.add_argument('--search-url', default='http://127.0.0.1:19200')
    args = parser.parse_args()
    month_bounds(args.month)
    folder = args.folder or Path('data/online-retail') / args.month
    if args.action == 'prepare':
        prepare(folder, args.month)
    else:
        if json.loads((folder / 'manifest.json').read_text())['month'] != args.month:
            parser.error('Requested month differs from saved sample')
        load(folder, args.s3_url, args.search_url)


if __name__ == '__main__':
    main()
