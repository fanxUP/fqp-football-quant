"""Reuse only verified complete dates of a published league schedule."""

from datetime import timedelta


def published(db, league, first, day):
    with db, db.cursor() as cur:
        cur.execute(
            """
        with latest as (
          select distinct on (cs.id) b.id,b.quality,b.source_as_of
          from competitions c join competition_seasons cs on cs.competition_id=c.id
          join seasons s on s.id=cs.season_id
          join league_reference_batches b on b.competition_season_id=cs.id
          where c.competition_name_cn=%s and %s between s.start_date and s.end_date
          and b.state='published' and b.source_name='titan007'
          order by cs.id,b.source_as_of desc nulls last,b.imported_at desc,b.id desc
        )
        select b.id,(b.source_as_of at time zone 'Asia/Shanghai')::date,
          b.quality->'config'->>'expected_fixtures', f.source_match_id,
          f.kickoff at time zone 'Asia/Shanghai',f.home_team_id,f.away_team_id,
          f.status,f.home_goals,f.away_goals
        from latest b join league_reference_fixtures f on f.batch_id=b.id
        where b.quality->>'fixture_coverage_complete'='true'
        order by f.kickoff,f.source_match_id""",
            (league, day),
        )
        rows = cur.fetchall()
    if not rows or len({r[0] for r in rows}) != 1 or str(len(rows)) != rows[0][2]:
        return []
    if any(
        not r[1] or not r[4] or r[4].date() < first or not r[5] or not r[6] or r[5] == r[6]
        for r in rows
    ):
        return []
    return rows


def prefix(rows, first, now, targets, *, covered=None):
    if not rows or not targets:
        return first, {}
    for kickoff, teams in targets:
        if sum(r[4] == kickoff and list(r[5:7]) == teams for r in rows) != 1:
            return first, {}
    stop = min(now.date() - timedelta(days=1), rows[0][1], min(t.date() for t, _ in targets))
    gaps = set()
    games = {}
    for _, _, _, ref, kt, h, a, status, hg, ag in rows:
        if kt.date() >= stop:
            break
        if status != "finished" or hg is None or ag is None or min(hg, ag) < 0:
            gaps.add(kt.date())
            continue
        games["titan007:" + str(ref)] = dict(start=kt, home=h, away=a, hg=hg, ag=ag)
    resume = min(gaps, default=stop)
    if covered is not None:
        # After a postponed game, only request dates with unresolved results.
        covered.update(resume + timedelta(days=i) for i in range((stop - resume).days))
        covered.difference_update(gaps)
    else:
        stop = resume
    return max(first, resume), {
        k: g for k, g in games.items() if g["start"].date() < stop and g["start"].date() not in gaps
    }


def related(games, teams):
    return {k: g for k, g in games.items() if g["home"] in teams or g["away"] in teams}
