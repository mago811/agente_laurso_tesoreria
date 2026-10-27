"""Aritmética de días hábiles (lunes a viernes, menos feriados configurados)."""
from __future__ import annotations

from collections.abc import Collection
from datetime import date, timedelta


def es_habil(d: date, feriados: Collection[date] = ()) -> bool:
    return d.weekday() < 5 and d not in feriados


def distancia_habil(a: date, b: date, feriados: Collection[date] = ()) -> int:
    """Cantidad de días hábiles en el intervalo (min, max]. Misma fecha → 0."""
    desde, hasta = min(a, b), max(a, b)
    dias = 0
    d = desde + timedelta(days=1)
    while d <= hasta:
        if es_habil(d, feriados):
            dias += 1
        d += timedelta(days=1)
    return dias


def sumar_dias_habiles(d: date, n: int, feriados: Collection[date] = ()) -> date:
    resultado = d
    while n > 0:
        resultado += timedelta(days=1)
        if es_habil(resultado, feriados):
            n -= 1
    return resultado
