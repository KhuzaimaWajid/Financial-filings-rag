import math

from app.config import EMBEDDING_DIM, Settings
from app.search.embedder import HashingEmbedder, get_embedder


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


def test_hashing_embedder_is_deterministic_normalised_and_right_sized():
    e = HashingEmbedder()
    a, b = e.encode(["Supply chain risk from a single supplier", "Supply chain risk from a single supplier"])
    assert a == b and len(a) == EMBEDDING_DIM
    assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0, rel_tol=1e-9)


def test_similar_texts_are_closer_than_unrelated_ones():
    e = HashingEmbedder()
    q, near, far = e.encode(
        [
            "single source supplier semiconductor shortage",
            "We depend on a single source supplier for semiconductor components and a shortage would hurt us",
            "The board declared a quarterly dividend payable to shareholders of record",
        ]
    )
    assert cosine(q, near) > cosine(q, far) + 0.1


def test_empty_text_gives_zero_vector_not_nan():
    [v] = HashingEmbedder().encode([""])
    assert v == [0.0] * EMBEDDING_DIM


def test_get_embedder_respects_backend_and_caches():
    s = Settings.from_env({"EMBEDDING_BACKEND": "hash"})
    assert isinstance(get_embedder(s), HashingEmbedder)
    assert get_embedder(s) is get_embedder(s)
    minilm = get_embedder(Settings.from_env({}))
    assert minilm.dim == EMBEDDING_DIM and "MiniLM" in minilm.name  # constructed lazily: no model download here
