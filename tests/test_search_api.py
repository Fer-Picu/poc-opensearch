from search_api.main import build_query


def test_text_search_boosts_exact_product_code_and_paginates():
    query = build_query('tea', 'United Kingdom', None, 10, 5)
    assert query['from'] == 10
    assert query['size'] == 5
    assert query['query']['bool']['filter'] == [{'term': {'countries': 'United Kingdom'}}]
    assert query['query']['bool']['minimum_should_match'] == 1
    assert query['sort'] == [{'_score': 'desc'}, {'product_id': 'asc'}]


def test_exact_product_lookup_can_be_combined_with_country_filter():
    query = build_query(None, 'France', '10002', 0, 10)
    assert query['query']['bool']['filter'] == [
        {'term': {'countries': 'France'}},
        {'term': {'product_id': '10002'}},
    ]
    assert 'should' not in query['query']['bool']
