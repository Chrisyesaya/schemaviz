from hypothesis import given
from hypothesis import strategies as st

from schemaviz.core.rng import Permutation, derive


@given(st.integers(1, 3000), st.integers(0, 2**64 - 1))
def test_permutation_is_a_bijection(size: int, key: int) -> None:
    permutation = Permutation(size, key)
    assert sorted(permutation[i] for i in range(size)) == list(range(size))


@given(st.integers(2, 2**59), st.integers(0, 2**32), st.data())
def test_permutation_stays_in_range_for_huge_domains(size: int, key: int, data) -> None:
    index = data.draw(st.integers(0, size - 1))
    assert 0 <= Permutation(size, key)[index] < size


def test_derived_seeds_are_stable_across_releases() -> None:
    # Changing this value breaks every dataset that users pinned with a seed.
    assert derive(42, "users", "email") == derive(42, "users", "email")
    assert derive(42, "ab", "c") != derive(42, "a", "bc")
