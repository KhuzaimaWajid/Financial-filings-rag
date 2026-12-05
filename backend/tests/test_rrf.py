import pytest

from app.search.rrf import reciprocal_rank_fusion


def ids(fused):
    return [f.id for f in fused]


def test_document_found_by_both_lists_beats_a_single_list_winner():
    fused = reciprocal_rank_fusion({"vector": [1, 2, 3], "keyword": [9, 2, 8]})
    assert ids(fused)[0] == 2  # rank 2 + rank 2 beats rank 1 + absent
    assert fused[0].ranks == {"vector": 2, "keyword": 2}


def test_scores_follow_the_formula():
    fused = reciprocal_rank_fusion({"a": [10, 20], "b": [20]}, k=60)
    by_id = {f.id: f for f in fused}
    assert by_id[10].score == pytest.approx(1 / 61)
    assert by_id[20].score == pytest.approx(1 / 62 + 1 / 61)


def test_k_flattens_the_advantage_of_first_place():
    steep = reciprocal_rank_fusion({"a": [1, 2]}, k=0)
    flat = reciprocal_rank_fusion({"a": [1, 2]}, k=60)
    assert steep[0].score / steep[1].score == pytest.approx(2.0)
    assert flat[0].score / flat[1].score < 1.02


def test_weights_change_the_winner():
    lists = {"vector": [1], "keyword": [2]}
    assert ids(reciprocal_rank_fusion(lists, weights={"keyword": 3.0}))[0] == 2
    assert ids(reciprocal_rank_fusion(lists, weights={"vector": 3.0}))[0] == 1


def test_ties_break_by_best_rank_then_id():
    fused = reciprocal_rank_fusion({"a": [5, 6], "b": [6, 5]})
    # 5 and 6 have identical scores and identical best rank -> lower id first
    assert ids(fused) == [5, 6]
    fused = reciprocal_rank_fusion({"a": [7], "b": [3]})
    assert ids(fused) == [3, 7]


def test_duplicates_inside_one_list_count_once_at_best_position():
    fused = reciprocal_rank_fusion({"a": [1, 1, 2]})
    assert ids(fused) == [1, 2]
    assert fused[1].ranks["a"] == 2  # not 3


def test_empty_inputs():
    assert reciprocal_rank_fusion({}) == []
    assert reciprocal_rank_fusion({"a": [], "b": []}) == []
    assert ids(reciprocal_rank_fusion({"a": [], "b": [4, 5]})) == [4, 5]


def test_negative_k_rejected():
    with pytest.raises(ValueError):
        reciprocal_rank_fusion({"a": [1]}, k=-1)
