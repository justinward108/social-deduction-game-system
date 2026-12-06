"""Helpers for saving engine state as plain JSON (no pickle)."""
from __future__ import annotations

import random


def rng_dump(rng: random.Random) -> list:
    version, state, gauss = rng.getstate()
    return [version, list(state), gauss]


def rng_load(data: list) -> random.Random:
    rng = random.Random()
    rng.setstate((data[0], tuple(data[1]), data[2]))
    return rng


def int_keys(d: dict | None) -> dict:
    return {int(k): v for k, v in (d or {}).items()}


def opt_int(v):
    return None if v is None else int(v)
