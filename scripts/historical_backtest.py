"""League-separated, score-only walk-forward evaluation. No market or production writes."""

import json
import os
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
from itertools import groupby
from statistics import fmean

import psycopg2

from scripts.dixon_coles_model import dixon_coles_matrix
from scripts.elo_model import elo_to_1x2, initial_elo_for_team, process_match_results
from scripts.english_score_history import Game, load_games
from scripts.evaluation_metrics import brier_score, compute_calibration, log_loss_score
from scripts.maher_goal_rate_runtime import MIN_MAHER_MATCHES, load_trained_goal_rates
from scripts.market_metric_validation import spf_probability_vector
from scripts.mle_trainer import _fit_rho, fit_maher_poisson_dataset
from scripts.model_artifact_identity import canonical_json_bytes
from scripts.poisson_model import derive_1x2, score_matrix
from scripts.training_manifest import (
    OFFICIAL_TIMEZONE,
    CandidateMatch,
    TrainingDataset,
    build_training_dataset,
)

MODELS = ("elo", "maher_poisson", "dixon_coles", "league_rate")
VERSION = "historical-scores/v1"


def _local(time):
    if time.utcoffset() is None:
        raise ValueError("History requires a timezone-aware cutoff")
    return time.astimezone(OFFICIAL_TIMEZONE)


def _check_unique(games):
    if len({g.mid for g in games}) != len(games):
        raise ValueError("Duplicate matchId in history")


def historical_dataset(
    games: list[Game], league: int, cutoff: datetime, *, min_matches: int = 3
) -> TrainingDataset:
    """Construct a separate simulation manifest. Never invent official observation times."""
    local = _local(cutoff).replace(tzinfo=None)
    if league not in (36, 37) or min_matches < 1:
        raise ValueError("Invalid league or minimum team count")
    _check_unique(games)
    candidates = []
    sources = {}
    for game in games:
        if game.league != league or game.exclusion or game.release >= cutoff or game.goals is None:
            continue
        # No caller-supplied features, season aggregates, final ratings or current model.
        candidates.append(
            CandidateMatch(
                match_id=game.mid,
                result_id=game.mid,
                kickoff_at=_local(game.kickoff).replace(tzinfo=None),
                home_team_id=game.home,
                away_team_id=game.away,
                home_goals=game.goals[0],
                away_goals=game.goals[1],
                match_status="settled",
                official_publish_time=None,
            )
        )
        source = "official_supplement" if game.supplement else "titan007"
        timing = "finished" if game.finished_at else "estimated_3h"
        sources[game.mid] = (
            f"league_reference:{game.batch}:{game.season}:{source}:{timing}:{_local(game.release).isoformat()}"
        )
    # Apply the unchanged team-history selector to the released prefix only.
    # A strict official cutoff here would request JC observation receipts instead.
    selected = build_training_dataset(candidates, min_matches=min_matches)
    samples = tuple(replace(s, label_source=sources[s.match_id]) for s in selected.samples)
    manifest = replace(
        selected.manifest,
        included=samples,
        cutoff_at=local.isoformat(timespec="microseconds"),
        selection_version=f"{VERSION}/league-{league}",
    )
    payload = manifest.to_dict()
    del payload["sha256"]
    digest = sha256(canonical_json_bytes(payload)).hexdigest()
    return TrainingDataset(samples=samples, manifest=replace(manifest, sha256=digest))


def _outcome(home, away):
    return "3" if home > away else "0" if home < away else "1"


def fit_history(games, league, cutoff):
    """Refit on the eligible prefix only. The fit is independent of previous runs."""
    dataset = historical_dataset(games, league, cutoff)
    params = fit_maher_poisson_dataset(dataset)
    model = {
        "maher_poisson": params,
        "dixon_coles_rho": _fit_rho(dataset, params)
        if "error" not in params
        else {"error": "cascade"},
    }
    # Same key convention as models read from JSON by the prediction runtime.
    for key in ("team_match_counts", "attack", "defense"):
        if key in params:
            params[key] = {str(k): v for k, v in params[key].items()}
    tier = "top5" if league == 36 else "second"
    initial = initial_elo_for_team(tier)
    ratings = defaultdict(lambda: initial)
    outcomes = Counter()
    release = {g.mid: g.release for g in games if g.league == league and g.release < cutoff}
    for row in sorted(dataset.samples, key=lambda r: (release[r.match_id], r.match_id)):
        h, a = row.home_team_id, row.away_team_id
        ratings[h], ratings[a] = process_match_results(
            ratings[h], ratings[a], row.home_goals, row.away_goals, tier
        )
        outcomes[_outcome(row.home_goals, row.away_goals)] += 1
    model["elo"] = dict(ratings)
    model["league_rate"] = {
        code: (outcomes[code] + 1) / (len(dataset.samples) + 3) for code in ("3", "1", "0")
    }
    model["last_release"] = max(
        (_local(release[s.match_id]).isoformat() for s in dataset.samples), default=None
    )
    # Keep frozen fit identity separate from the exact sample manifest hash.
    identity = {
        **model,
        "maher_poisson": {k: v for k, v in params.items() if k != "training_manifest"},
    }
    model["parameter_hash"] = sha256(
        json.dumps(identity, sort_keys=True, default=str, allow_nan=False).encode()
    ).hexdigest()
    return model


def _forecast(model, home, away):
    """The predictor receives two IDs and the frozen fit. No target scores or database."""
    params = model["maher_poisson"]
    if "error" in params:
        return None, "warmup"
    if not params["converged"]:
        return None, "not_converged"
    if min(params["team_match_counts"].get(str(t), 0) for t in (home, away)) < MIN_MAHER_MATCHES:
        return None, "team_history"
    rates = load_trained_goal_rates(model, dict(home_team_id=home, away_team_id=away))
    if rates is None:
        return None, "invalid_rates"
    h, a = rates.home_lambda, rates.away_lambda
    matrix = score_matrix(h, a)
    rho = model["dixon_coles_rho"]["rho"]
    probabilities = {
        "maher_poisson": derive_1x2(matrix),
        "dixon_coles": derive_1x2(dixon_coles_matrix(matrix, h, a, rho)),
        "elo": elo_to_1x2(model["elo"][home], model["elo"][away]),
        "league_rate": model["league_rate"],
    }
    if not all(spf_probability_vector(p) for p in probabilities.values()):
        raise ValueError("Invalid historical probability vector")
    return dict(
        training_count=params["n_matches"],
        manifest=params["training_manifest"]["sha256"],
        parameter_hash=model["parameter_hash"],
        last_release=model["last_release"],
        probabilities=probabilities,
    ), None


def _metrics(rows):
    summary = {}
    for name in MODELS:
        pairs = [
            (r["forecast"]["probabilities"][name], _outcome(*r["score"]))
            for r in rows
            if r["forecast"] and r["score"] is not None
        ]
        if not pairs:
            summary[name] = dict(
                n=0, accuracy=None, brier=None, log_loss=None, top_calibration=None
            )
            continue
        # Ties use a fixed home/draw/away order for all four distributions.
        tops = [
            (max(p.values()), int(max(("3", "1", "0"), key=p.__getitem__) == y)) for p, y in pairs
        ]
        summary[name] = dict(
            n=len(pairs),
            top_calibration=compute_calibration(tops) if len(tops) >= 10 else None,
            accuracy=fmean(hit for _, hit in tops),
            brier=fmean(brier_score(p, y) for p, y in pairs),
            log_loss=fmean(log_loss_score(p, y) for p, y in pairs),
        )
    return summary


def simulate(games: list[Game], as_of: datetime):
    """Freeze forecasts for each simultaneous group. Reveal answers only for evaluation."""
    as_of = _local(as_of)
    _check_unique(games)
    leagues = {}
    forecasts = {}
    for league in sorted({g.league for g in games}):
        pool = [g for g in games if g.league == league and not g.exclusion]
        # Separate the schedule from the answer stream. The training call only receives
        # released results, even if the selector inside fit_history were to change.
        targets = sorted((g.decision, g.mid, g.home, g.away) for g in pool if g.decision < as_of)
        answers = sorted(
            (g for g in pool if g.goals is not None and g.release < as_of),
            key=lambda g: (g.release, g.mid),
        )
        times = [g.release for g in answers]
        windows = 0
        for cutoff, group in groupby(targets, key=lambda target: target[0]):
            prefix = answers[: bisect_left(times, cutoff)]
            model = fit_history(prefix, league, cutoff)
            windows += 1
            for _, mid, home, away in group:
                forecasts[mid] = _forecast(model, home, away)
        # This final fit is for future use only, never passed to historical forecasts.
        leagues[str(league)] = dict(windows=windows, final=fit_history(answers, league, as_of))

    rows = []
    groups = defaultdict(list)
    for g in sorted(games, key=lambda g: (g.decision, g.mid)):
        forecast, reason = forecasts.get(g.mid, (None, g.exclusion or "not_due"))
        score = g.goals if not g.exclusion and g.release < as_of else None
        if forecast and score is None:
            reason = "pending_score"
        row = dict(
            id=g.mid,
            league=g.league,
            season=g.season,
            batch=g.batch,
            home=g.home,
            away=g.away,
            kickoff=_local(g.kickoff).isoformat(),
            decision=_local(g.decision).isoformat(),
            release=_local(g.release).isoformat(),
            estimated=g.finished_at is None,
            alternate=_local(g.alternate).isoformat() if g.alternate else None,
            supplement=g.supplement,
            score=score,
            forecast=forecast,
            status=reason or "evaluated",
        )
        rows.append(row)
        groups[str(g.league)].append(row)
        groups[f"{g.league}/{g.season}"].append(row)
    groups["all"] = rows
    return dict(
        mode=VERSION,
        as_of=as_of.isoformat(),
        leagues=leagues,
        matches=rows,
        counts=Counter(r["status"] for r in rows),
        metrics={key: _metrics(group) for key, group in groups.items()},
    )


def run_historical(as_of=None):
    """Release the read-only snapshot before starting CPU-bound rolling fits."""
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as conn:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with conn.cursor() as cur:
            cur.execute("SELECT transaction_timestamp()")
            snapshot = cur.fetchone()[0]
        if as_of is not None and _local(as_of) > snapshot:
            raise ValueError("Cutoff cannot be later than the source snapshot")
        games = load_games(conn)
    return simulate(games, as_of or snapshot)
