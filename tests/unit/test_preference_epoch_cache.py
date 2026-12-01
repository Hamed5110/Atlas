"""A preference read that overlaps a save must not be cached."""

# ruff: noqa: D103

from airfare_management.infrastructure.preference_epoch import EpochPreferenceCache


def test_read_started_before_a_save_is_not_cached() -> None:
    cache = EpochPreferenceCache()
    key = ("user",)
    epoch = cache.begin()
    cache.clear()
    assert cache.store(key, {"ui.theme": "arctic-sky"}, ttl=300, epoch=epoch, now=10.0) is False
    assert cache.read(key, now=11.0) is None


def test_read_after_a_save_is_cached_until_the_ttl() -> None:
    cache = EpochPreferenceCache()
    key = ("user",)
    cache.clear()
    epoch = cache.begin()
    assert cache.store(key, {"ui.theme": "honey-cream"}, ttl=300, epoch=epoch, now=20.0) is True
    assert cache.read(key, now=21.0) == {"ui.theme": "honey-cream"}
    assert cache.read(key, now=320.0) is None
