"""Check only a finite rational Laurent-log sum on x > 0."""

import re
from collections import defaultdict
from fractions import Fraction


class Unsupported(ValueError):
    pass


def rational(text: str) -> Fraction:
    if re.fullmatch(r"-?[0-9]{1,6}(?:/[1-9][0-9]{0,5})?", text) is None:
        raise Unsupported()
    return Fraction(text)


def coefficients(terms: list[dict[str, int | str]]) -> dict[tuple[int, int], Fraction]:
    total: defaultdict[tuple[int, int], Fraction] = defaultdict(Fraction)
    for term in terms:
        p, q, c = term["p"], term["q"], term["c"]
        if type(p) is not int or type(q) is not int or type(c) is not str:
            raise Unsupported()
        if not (-8 <= p <= 8 and 0 <= q <= 4):
            raise Unsupported()
        total[p, q] += rational(c)
    return {powers: c for powers, c in total.items() if c}


def run(
    arguments: dict[str, list[dict[str, int | str]]],
    config: dict[str, list[dict[str, int | str]] | str],
) -> dict[str, str | bool]:
    integrand, initial_value = config["integrand"], config["initial"]
    if not isinstance(integrand, list) or not isinstance(initial_value, str):
        raise ValueError("Invalid checker configuration")
    target = coefficients(integrand)
    initial = rational(initial_value)
    try:
        candidate = coefficients(arguments["terms"])
    except Unsupported:
        return {
            "status": "unsupported",
            "domain": "x > 0",
            "reason": "Expected rational c, -8 <= p <= 8, 0 <= q <= 4.",
        }
    derivative: defaultdict[tuple[int, int], Fraction] = defaultdict(Fraction)
    for (p, q), coefficient in candidate.items():
        if p:
            derivative[p - 1, q] += coefficient * p
        if q:
            derivative[p - 1, q - 1] += coefficient * q
    at_one = sum((c for (_, q), c in candidate.items() if q == 0), Fraction())
    return {
        "status": "checked",
        "domain": "x > 0",
        "derivative_matches": {powers: c for powers, c in derivative.items() if c} == target,
        "initial_matches": at_one == initial,
        "value_at_1": str(at_one),
    }
