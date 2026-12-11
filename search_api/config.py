"""Operator-controlled query configuration, independent of ingestion tooling."""
from urllib.parse import urlsplit

ALIAS = 'online-retail-products'


def search_url(value):
    try:
        parsed = urlsplit(value)
        port = parsed.port
        if (parsed.scheme not in {'http', 'https'} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in {'', '/'} or parsed.query or parsed.fragment
                or any(c.isspace() for c in value) or (port is not None and port < 1)):
            raise ValueError
    except ValueError:
        raise ValueError('OPENSEARCH_URL must be an HTTP(S) origin without credentials, path or query') from None
    return value.rstrip('/')
