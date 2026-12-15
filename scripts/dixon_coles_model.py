"""Apply Dixon-Coles low-score corrections without changing the Poisson source."""


def dixon_coles_matrix(
    base: dict[str, float], home: float, away: float, rho: float
) -> dict[str, float]:
    adjusted = base.copy()
    for score, factor in (
        ("0:0", 1 - home * away * rho),
        ("0:1", 1 + home * rho),
        ("1:0", 1 + away * rho),
        ("1:1", 1 - rho),
    ):
        adjusted[score] = max(0.0, base[score] * factor)
    total = sum(adjusted.values())
    return {k: v / total for k, v in adjusted.items()}
