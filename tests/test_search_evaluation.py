from scripts.evaluate_search import score_case


def test_known_item_rank_is_not_precision():
    case = {'relevant_ids': ['target']}
    assert score_case(case, ['other', 'target'], 10, 10) == {
        'passed': 1, 'first_relevant_rank': 2, 'reciprocal_rank': 0.5}
    assert score_case(case, ['other', 'target'], 10, 1)['reciprocal_rank'] == 0


def test_negative_controls_do_not_inflate_relevance_metrics():
    assert score_case({'expect_zero': True}, [], 0, 10) == {
        'passed': 1, 'first_relevant_rank': None, 'reciprocal_rank': None}
    assert score_case({'expect_zero': True}, ['unexpected'], 1, 10)['passed'] == 0
