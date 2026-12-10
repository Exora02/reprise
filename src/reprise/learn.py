"""Learn from your review answers.

A small logistic regression over the evidence behind each track score (title, artists,
duration, album...). Trained on the candidates you picked (1) and the ones you passed
over (0). Its probability may move a score by 0.15 at most, so it sharpens the rules
without being able to override them.
"""

from __future__ import annotations

import math

from .store import Store

FEATURES = ["title_exact", "title_close", "title_translit", "artists_all", "artist_translit",
            "dur_known", "dur_2", "dur_5", "dur_10", "album_same", "soft"]
MIN_ANSWERS, MIN_EACH = 20, 5


def _x(features: dict) -> list[float]:
    return [float(features.get(k, 0)) for k in FEATURES]


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def fit(rows: list[tuple[dict, int]], steps: int = 600, rate: float = 0.5, l2: float = 0.01) -> dict | None:
    """Logistic regression by gradient descent. None until there are enough answers of both kinds."""
    positives = sum(y for _, y in rows)
    if len(rows) < MIN_ANSWERS or positives < MIN_EACH or len(rows) - positives < MIN_EACH:
        return None
    xs, ys = [_x(f) for f, _ in rows], [y for _, y in rows]
    w, b, n = [0.0] * len(FEATURES), 0.0, len(rows)
    for _ in range(steps):
        gw, gb = [l2 * wi for wi in w], 0.0
        for x, y in zip(xs, ys):
            err = _sigmoid(b + sum(wi * xi for wi, xi in zip(w, x))) - y
            gb += err / n
            for i, xi in enumerate(x):
                gw[i] += err * xi / n
        w = [wi - rate * g for wi, g in zip(w, gw)]
        b -= rate * gb
    return {"w": dict(zip(FEATURES, w)), "b": b, "answers": n}


def predictor(model: dict | None):
    if not model:
        return None
    w, b = [model["w"].get(k, 0.0) for k in FEATURES], model["b"]
    return lambda features: _sigmoid(b + sum(wi * xi for wi, xi in zip(w, _x(features))))


def retrain(store: Store) -> dict | None:
    model = fit(store.answered_tracks())
    store.set_setting("model", model)
    return model


def load(store: Store):
    return predictor(store.get_setting("model")) if store.prefs().learn else None
