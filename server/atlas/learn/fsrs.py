"""Agendamento de revisões com FSRS-5 (Free Spaced Repetition Scheduler), pesos padrão.

Cada exemplo praticado vira um cartão com estabilidade S (dias até a lembrança cair para 90%)
e dificuldade D (1–10). As notas vêm das respostas, sem autoavaliação:
  1 (errou ou desistiu) · 2 (acertou com pista) · 3 (acertou de primeira).
Referência: https://github.com/open-spaced-repetition/fsrs4anki/wiki/The-Algorithm
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

W = (
    0.40255, 1.18385, 3.173, 15.69105, 7.1949, 0.5345, 1.4604, 0.0046, 1.54575, 0.1192,
    1.01925, 1.9395, 0.11, 0.29605, 2.2698, 0.2315, 2.9898, 0.51655, 0.6621,
)  # fmt: skip
DECAY = -0.5
FACTOR = 19 / 81
RETENTION = 0.9  # probabilidade de lembrar no dia agendado
AGAIN, HARD, GOOD, EASY = 1, 2, 3, 4
RELEARN = timedelta(minutes=10)  # um exemplo esquecido volta na mesma sessão de estudo
MAX_DAYS = 365


@dataclass
class Card:
    stability: float
    difficulty: float
    reps: int
    lapses: int
    last_review: datetime
    due: datetime


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def retrievability(elapsed_days: float, stability: float) -> float:
    return (1 + FACTOR * max(elapsed_days, 0) / stability) ** DECAY


def interval_days(stability: float, retention: float = RETENTION) -> float:
    return stability / FACTOR * (retention ** (1 / DECAY) - 1)


def _d0(grade: int) -> float:
    return _clamp(W[4] - math.exp(W[5] * (grade - 1)) + 1, 1, 10)


def _next_difficulty(d: float, grade: int) -> float:
    damped = d + (-W[6] * (grade - 3)) * (10 - d) / 9
    return _clamp(W[7] * _d0(EASY) + (1 - W[7]) * damped, 1, 10)


def _recall_stability(d: float, s: float, r: float, grade: int) -> float:
    hard = W[15] if grade == HARD else 1
    easy = W[16] if grade == EASY else 1
    return s * (1 + math.exp(W[8]) * (11 - d) * s ** (-W[9]) * (math.exp(W[10] * (1 - r)) - 1) * hard * easy)


def _forget_stability(d: float, s: float, r: float) -> float:
    return min(s, W[11] * d ** (-W[12]) * ((s + 1) ** W[13] - 1) * math.exp(W[14] * (1 - r)))


def _short_term_stability(s: float, grade: int) -> float:
    return s * math.exp(W[17] * (grade - 3 + W[18]))


def review(card: Card | None, grade: int, now: datetime) -> Card:
    """Novo estado do cartão depois de uma resposta com nota `grade` no instante `now`."""
    if grade not in (AGAIN, HARD, GOOD, EASY):
        raise ValueError(f"nota inválida: {grade}")
    if card is None:
        s, d, reps, lapses = W[grade - 1], _d0(grade), 1, 0
    else:
        elapsed = (now - card.last_review).total_seconds() / 86400
        if elapsed < 1:  # de novo no mesmo dia
            s = _short_term_stability(card.stability, grade)
        else:
            r = retrievability(elapsed, card.stability)
            s = (
                _recall_stability(card.difficulty, card.stability, r, grade)
                if grade > AGAIN
                else _forget_stability(card.difficulty, card.stability, r)
            )
        d = _next_difficulty(card.difficulty, grade)
        reps, lapses = card.reps + 1, card.lapses + (grade == AGAIN)
    s = _clamp(s, 0.01, 36500)
    if grade == AGAIN:
        due = now + RELEARN
    else:
        due = now + timedelta(days=_clamp(round(interval_days(s)), 1, MAX_DAYS))
    return Card(stability=s, difficulty=d, reps=reps, lapses=lapses, last_review=now, due=due)
