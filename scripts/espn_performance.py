"""Check cached ESPN player totals against previously verified match sections."""

import hashlib
import json
from collections import Counter

import psycopg2
from psycopg2.extras import execute_values

from scripts.pl_window import norm
from scripts.reviewed_appearances import reviewed_appearances
from scripts.scoreboard_details import DIR, games, provider_fixture


def players(d, g, apps, stats):
    minutes = {p["player_id"]: (p["side"], p["minutes"]) for p in apps["players"]}
    rows = []
    own = Counter()
    for team in d["rosters"]:
        side = team["homeAway"]
        for p in team["roster"]:
            if not (p["starter"] or p["subbedIn"]):
                continue
            key = "espn:" + p["athlete"]["id"]
            if key not in minutes or minutes[key][0] != side:
                return
            fields = {s["name"]: s["value"] for s in p["stats"]}
            vals = [
                fields[k]
                for k in ("totalShots", "shotsOnTarget", "totalGoals", "goalAssists", "ownGoals")
            ]
            if any(v < 0 or int(v) != v for v in vals) or not 0 <= vals[2] <= vals[1] <= vals[0]:
                return
            own[side] += vals[4]
            rows.append(
                (
                    g["fixture_id"],
                    key,
                    side,
                    p["athlete"]["displayName"],
                    minutes[key][1],
                    *map(int, vals[:4]),
                    None,
                    None,
                    None,
                    None,
                    None,
                )
            )
    if len(set(r[1] for r in rows)) != len(rows) or {r[1] for r in rows} != set(minutes):
        return
    for s, other in (("home", "away"), ("away", "home")):
        team = [r for r in rows if r[2] == s]
        if len(team) < 11 or sum(r[7] for r in team) + own[other] != g[s[0] + "g"]:
            return
        if not sum(r[5] for r in team) or any(
            sum(r[i] for r in team) != int(stats[k][s]) for i, k in [(5, "射门"), (6, "射正")]
        ):
            return
    return rows


def regulation(d, g, apps, stats):
    # Full-time player totals may include extra time. Require an exact
    # regulation reconciliation and unique names within each participating side.
    teams = {
        x["team"]["displayName"]: x["homeAway"]
        for x in d["header"]["competitions"][0]["competitors"]
    }
    by_name = {}
    fields = {}
    for p in apps["players"]:
        key = (p["side"], p["player_name"])
        if key in by_name:
            return
        by_name[key] = p["player_id"]
        fields[p["player_id"]] = [0, 0, 0, 0]
    # ESPN uses different labels in commentary and the roster. Scope to
    # reviewed athlete IDs and reject collisions on the same side.
    aliases = {
        "espn:225430": "Corey Blackett-Taylor",
        "espn:266423": "Mike Fondop",
        "espn:229967": "Maximilian Kilman",
        "espn:182129": "Matty Virtue",
        "espn:361838": "Lamine Fanne",
        "espn:237985": "Matty Godden",
        "espn:140008": "Nathaniel Méndez-Laing",
        "espn:100918": "Jay Rodriguez",
        "espn:312940": "Rob Street",
        "espn:262796": "Josh Edwards",
        "espn:191026": "Marcus Harness",
        "espn:333425": "Tommy McDermott",
        "espn:319226": "Lasse Nordås",
    }
    for (side, _), pid in list(by_name.items()):
        if pid in aliases and by_name.setdefault((side, aliases[pid]), pid) != pid:
            return
    seen = set()
    own_goals = Counter()
    ended = False
    for row in d["commentary"]:
        p = row.get("play")
        if not p:
            continue
        kind = p["type"]["text"]
        if kind in ("End Regular Time", "End of Second Half", "End Match"):
            ended = True
        if kind == "Own Goal" and p["period"]["number"] in (1, 2):
            # ESPN credits the beneficiary team. No attacking shot or scorer.
            beneficiary = teams[p["team"]["displayName"]]
            defending = "home" if beneficiary == "away" else "away"
            defender = p["participants"][0]["athlete"]["displayName"]
            if (
                (defending, defender) not in by_name
                or p["id"] in seen
                or not row["text"].startswith("Own Goal by " + defender + ",")
            ):
                return
            seen.add(p["id"])
            own_goals[beneficiary] += 1
            continue
        goal = kind.startswith("Goal - ") or kind in ("Goal", "Penalty - Scored")
        if not goal and kind not in (
            "Shot On Target",
            "Shot Off Target",
            "Shot Blocked",
            "Shot Hit Woodwork",
        ):
            continue
        if p["period"]["number"] not in (1, 2):
            continue
        if p["id"] in seen:
            return
        seen.add(p["id"])
        side = teams[p["team"]["displayName"]]
        people = p["participants"]
        shooter = fields[by_name[side, people[0]["athlete"]["displayName"]]]
        shooter[0] += 1
        shooter[1] += int(goal or kind == "Shot On Target")
        shooter[2] += int(goal)
        if goal:
            assisted = "Assisted by " in p["text"]
            if assisted and len(people) == 1:
                # Some reports name the provider only in the goal description.
                tail = p["text"].split("Assisted by ", 1)[1]
                names = [
                    n
                    for team, n in by_name
                    if team == side
                    and n
                    and (
                        tail.startswith(n + ".")
                        or tail.startswith(n + " following ")
                        or tail.startswith(n + " with a ")
                    )
                ]
                if (
                    len(names) != 1
                    or by_name[side, names[0]] == by_name[side, people[0]["athlete"]["displayName"]]
                ):
                    return
                fields[by_name[side, names[0]]][3] += 1
                continue
            if len(people) != 1 + int(assisted):
                return
            if assisted:
                name = people[1]["athlete"]["displayName"]
                if "Assisted by " + name not in p["text"]:
                    tail = p["text"].partition("Assisted by ")[2]
                    label = tail.partition(" with a ")[0].partition(" following ")[0].rstrip(".")
                    if by_name.get((side, label)) == by_name[side, name]:
                        label = name
                    if (
                        not label
                        or norm(label) != norm(name)
                        or sum(s == side and norm(n) == norm(name) for s, n in by_name) != 1
                    ):
                        return
                fields[by_name[side, name]][3] += 1
    if not ended:
        return
    rows = []
    for p in apps["players"]:
        key = p["player_id"]
        rows.append(
            (
                g["fixture_id"],
                key,
                p["side"],
                p["player_name"],
                p["minutes"],
                *fields[key],
                None,
                None,
                None,
                None,
                None,
            )
        )
    for side in ("home", "away"):
        team = [r for r in rows if r[2] == side]
        if (
            len(team) < 11
            or sum(r[7] for r in team) + own_goals[side] != g[side[0] + "g"]
            or not sum(r[5] for r in team)
        ):
            return
        if any(
            sum(r[i] for r in team) != int(stats[k][side]) for i, k in [(5, "射门"), (6, "射正")]
        ):
            return
    return rows


def commentary_rows(d, g, apps, stats):
    """Recover unstructured shots only inside ESPN's explicit regulation boundaries."""
    teams = {
        t["team"]["displayName"]: t["homeAway"]
        for t in d["header"]["competitions"][0]["competitors"]
    }
    shots = []
    period = 0
    seen = set()
    for e in d.get("commentary", []):
        text = e["text"].strip()
        if text.startswith("First Half begins"):
            period = 1
        if text.startswith("Second Half begins") and period == 1:
            period = 2
        if text.startswith("Second Half ends,"):
            break
        if "Extra Time" in text or "Shootout" in text:
            return
        if not period:
            continue
        if e.get("play"):
            shots.append(e)
            continue
        kind = {
            "Attempt saved": "Shot On Target",
            "Attempt missed": "Shot Off Target",
            "Attempt blocked": "Shot Blocked",
        }.get(text.partition(". ")[0])
        if kind:
            name, _, tail = text.partition(". ")[2].partition(" (")
        else:
            name, _, tail = text.partition(" (")
            if not tail.partition(")")[2].startswith(
                (" hits the bar with ", " hits the left post with ", " hits the right post with ")
            ):
                continue
            kind = "Shot Hit Woodwork"
        team = tail.partition(")")[0]
        if not e.get("time") or team not in teams or (e["time"]["value"], text) in seen:
            return
        seen.add((e["time"]["value"], text))
        shots.append(
            dict(
                play=dict(
                    id="text:" + str(e["sequence"]),
                    period=dict(number=period),
                    type=dict(text=kind),
                    team=dict(displayName=team),
                    participants=[dict(athlete=dict(displayName=name))],
                )
            )
        )
    else:
        return
    if not seen or period != 2:
        return
    shots.append(dict(play=dict(type=dict(text="End Regular Time"))))
    return regulation({**d, "commentary": shots}, g, apps, stats)


def event_rows(d, fid, apps, sha):
    teams = {t["team"]["id"]: t["homeAway"] for t in d["header"]["competitions"][0]["competitors"]}
    roster = {(p["side"], p["player_id"]) for p in apps["players"]}
    seen = set()
    for event in d.get("keyEvents", []):
        kind = event["type"]["text"]
        if (
            kind
            not in (
                "Goal",
                "Penalty - Scored",
                "Yellow Card",
                "Red Card",
                "Penalty - Missed",
                "Penalty - Saved",
            )
            or event.get("shootout")
            or event.get("period", {}).get("number") not in (1, 2)
        ):
            continue
        people = event.get("participants", [])
        if not people or not event.get("id") or event["id"] in seen:
            continue
        side = teams.get(event.get("team", {}).get("id"))
        key = "espn:" + str(people[0].get("athlete", {}).get("id"))
        if (side, key) in roster:
            seen.add(event["id"])
            yield (fid, key, side, "espn:" + str(event["id"]), kind, sha)

    # Commentary sometimes lacks athlete IDs. Only unique, same-side roster names qualify.
    sides = {
        t["team"].get("displayName"): t["homeAway"]
        for t in d["header"]["competitions"][0]["competitors"]
    }
    names = {}
    for p in apps["players"]:
        pair = p["side"], p.get("player_name")
        names[pair] = p["player_id"] if pair not in names else None
    for row in d.get("commentary", []):
        play = row.get("play") or {}
        kind = play.get("type", {}).get("text")
        if kind not in {"Shot Blocked", "Shot On Target", "Shot Off Target", "Shot Hit Woodwork"}:
            continue
        if play.get("period", {}).get("number") not in (1, 2) or play.get("shootout"):
            continue
        people = play.get("participants")
        club = play.get("team", {}).get("displayName")
        if not people or not club or not play.get("id") or play["id"] in seen:
            continue
        side = sides.get(club)
        athlete = people[0].get("athlete", {})
        name = athlete.get("displayName")
        key = names.get((side, name))
        if not name or not key or (athlete.get("id") and key != "espn:" + str(athlete["id"])):
            continue
        seen.add(play["id"])
        yield (fid, key, side, "espn:" + str(play["id"]), kind, sha)


def run(db, apply):
    fixtures = {g["fixture_id"]: g for g in games(db).values() if g["timing_verified"]}
    counts = Counter()
    with db.cursor() as c:
        c.execute("""select a.fixture_id,a.source_url,a.source_sha256,a.payload,b.payload
        from football_match_details a join football_match_details b using(fixture_id)
        where a.section='appearances' and b.section='stats' and a.source_url like 'https://site.api.espn.com/%'
        and not exists(select from football_player_performance p where p.fixture_id=a.fixture_id)""")
        for fid, url, sha, apps, stats in c.fetchall():
            try:
                mid = url.split("=")[-1]
                if not mid.isdigit():
                    continue
                raw = (DIR / "bulk" / f"summary-{mid}.json").read_bytes()
                d = json.loads(raw)
                if hashlib.sha256(raw).hexdigest() != sha or d["header"]["id"] != mid:
                    counts["hash"] += 1
                    continue
                ref = "espn:" + mid
                corrected = reviewed_appearances(fid, sha, apps)
                if corrected is not apps:
                    ref += "#halftime"
                    apps = corrected
                rows = None
                match = d["header"]["competitions"][0]
                if provider_fixture(fixtures[fid]).get("reverse_sides"):
                    for group in (
                        match["competitors"],
                        d["rosters"],
                        d.get("boxscore", {}).get("teams", []),
                    ):
                        for t in group:
                            t["homeAway"] = {"home": "away", "away": "home"}[t["homeAway"]]
                if not any(
                    e.get("period", {}).get("number") in (3, 4) for e in d.get("keyEvents", [])
                ) and match["status"]["type"]["detail"] in ("FT", "FT-Pens"):
                    if all(
                        p.get("stats")
                        for t in d["rosters"]
                        for p in t["roster"]
                        if p["starter"] or p["subbedIn"]
                    ):
                        rows = players(d, fixtures[fid], apps, stats)
                        if not rows and match["status"]["type"]["detail"] == "FT":
                            from scripts.scoreboard_details import stats as team_stats

                            box = d.get("boxscore", {}).get("teams", [])
                            if len(box) == 2 and {x["homeAway"]: x["team"]["id"] for x in box} == {
                                x["homeAway"]: x["team"]["id"] for x in match["competitors"]
                            }:
                                totals = team_stats({"competitors": box})
                                if totals:
                                    rows = players(d, fixtures[fid], apps, totals)
                                    if rows:
                                        counts["provider_totals"] += 1
                                        ref += "#boxscore"
                if not rows:
                    events = list(event_rows(d, fid, apps, sha))
                    if events:
                        counts["partial_events"] += len(events)
                        if apply:
                            execute_values(
                                c,
                                "insert into football_player_events values %s on conflict do nothing",
                                events,
                            )
                            counts["events_added"] += c.rowcount
                    rows = regulation(d, fixtures[fid], apps, stats)
                    if not rows:
                        rows = commentary_rows(d, fixtures[fid], apps, stats)
                        if rows:
                            ref += "#commentary"
                    if rows and not ref.endswith("#commentary"):
                        counts["regular"] += 1
                        ref += "#regulation"
                if not rows:
                    counts["mismatch"] += 1
                    continue
                if apply:
                    execute_values(
                        c,
                        "insert into football_player_performance values %s",
                        [(*row, ref, sha) for row in rows],
                        page_size=len(rows),
                    )
                counts["fixtures"] += 1
                counts["players"] += len(rows)
            except (IndexError, KeyError, TypeError, ValueError, OSError) as exc:
                counts[str(exc)[:30]] += 1
            except psycopg2.Error:
                counts["errors"] += 1
    print(counts, flush=True)
    if counts["errors"]:
        raise RuntimeError("ESPN performance insert failures")
