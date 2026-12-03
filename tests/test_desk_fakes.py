"""The in-memory FakeStore keeps the same public coroutines, with the same
parameters, as the real `src.desk.store` — so tests written against the fake
describe calls the real store accepts."""

from __future__ import annotations

import inspect

from src.desk import store
from tests.desk_fakes import FakeStore


def _public_coroutines(obj) -> dict[str, inspect.Signature]:
    out = {}
    for name in dir(obj):
        if name.startswith("_"):
            continue
        fn = getattr(obj, name)
        if inspect.iscoroutinefunction(fn):
            out[name] = inspect.signature(fn)
    return out


def test_fake_store_mirrors_the_real_store():
    real = _public_coroutines(store)
    fake = _public_coroutines(FakeStore())
    assert set(real) == set(fake), set(real) ^ set(fake)
    for name, sig in real.items():
        real_params = [(p.name, p.kind) for p in sig.parameters.values()]
        fake_params = [(p.name, p.kind) for p in fake[name].parameters.values()]
        assert real_params == fake_params, name
