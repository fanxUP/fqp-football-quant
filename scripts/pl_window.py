"""Import club disclosures from the rendered PL 2026-27 summer transfer centre."""

import hashlib
import unicodedata
from collections import Counter, defaultdict

import psycopg2
from bs4 import BeautifulSoup

from scripts.live_squads import ALIASES, FPL_NAMES, ROOT

NAMES = {
    **FPL_NAMES,
    "Brighton and Hove Albion": "布赖顿",
    "Leeds United": "利兹联",
    "Manchester City": "曼彻斯特城",
    "Manchester United": "曼彻斯特联",
    "Newcastle United": "纽卡斯尔联",
    "Nottingham Forest": "诺丁汉森林",
    "Tottenham Hotspur": "托特纳姆热刺",
}
PEERS = {
    "Sheff Wed": "谢周三",
    "Grimsby": "格林斯比",
    "Wigan": "维冈竞技",
    "Barnet": "巴尼特",
    "Sevilla": "塞维利亚",
    "Koln": "科隆",
    "Derby County": "德比郡",
    "Burnley": "伯恩利",
    "Accrington Stanley": "阿克灵顿",
    "Man Utd": "曼彻斯特联",
    "Fiorentina": "佛罗伦萨",
    "Levante": "莱万特",
    **NAMES,
    "Birmingham City": "伯明翰",
    "Bolton": "博尔顿",
    "Bristol Rovers": "布里斯托流浪",
    "Colchester": "科切斯特联",
    "Elche": "埃尔切",
    "Exeter City": "埃克塞特城",
    "Fleetwood": "弗利特伍德",
    "Fleetwood Town": "弗利特伍德",
    "Huddersfield Town": "哈德斯菲尔德",
    "Ipswich": "伊普斯维奇",
    "Leyton Orient": "莱顿东方",
    "Lincoln": "林肯城",
    "Lincoln City": "林肯城",
    "Luton": "卢顿",
    "Luton Town": "卢顿",
    "Newport": "纽波特",
    "Newport County": "纽波特",
    "Walsall": "沃尔索尔",
    "Wigan Athletic": "维冈竞技",
    "Wimbledon": "AFC温布尔登",
    "West Brom": "西布罗姆维奇",
    "Wolves": "狼队",
    "Spurs": "托特纳姆热刺",
    "Man City": "曼彻斯特城",
    "West Ham": "西汉姆联",
    "Swansea City": "斯旺西",
    "Newcastle": "纽卡斯尔联",
    "Auxerre": "欧塞尔",
    "Barcelona": "巴塞罗那",
    "Getafe": "赫塔菲",
    "Hamburger SV": "汉堡",
    "Leipzig": "RB莱比锡",
    "Napoli": "那不勒斯",
    "Sassuolo": "萨索洛",
    "Torino": "都灵",
    "Toulouse": "图卢兹",
    "Valencia": "瓦伦西亚",
    "Werder Bremen": "云达不莱梅",
    "Peterborough": "彼得堡联",
    "Southampton": "南安普顿",
    "Burton Albion": "伯顿",
    "Cardiff": "加的夫城",
    "Crewe": "克鲁",
    "MK Dons": "米尔顿凯恩斯",
    "Notts County": "诺茨郡",
    "Stevenage": "斯蒂文尼奇",
    "Swindon": "斯文登",
    "Strasbourg": "斯特拉斯堡",
    "Sheff Utd": "谢菲尔德联",
    "Blackburn": "布莱克本",
    "Celta Vigo": "塞尔塔",
    "Stockport": "斯托克港",
    "Barnsley": "巴恩斯利",
    "Derby": "德比郡",
    "Portsmouth": "朴次茅斯",
    "Birmingham": "伯明翰",
    "Watford": "沃特福德",
    "Oxford United": "牛津联",
    "Preston": "普雷斯顿",
    "Millwall": "米尔沃尔",
    "Charlton": "查尔顿",
    "Swansea": "斯旺西",
    "Leicester": "莱切斯特城",
    "Wrexham": "雷克斯汉姆",
    "Norwich": "诺维奇",
    "Reading": "雷丁",
    "Stoke": "斯托克城",
    "Bristol City": "布里斯托尔城",
    "Middlesbrough": "米德尔斯堡",
}
TYPES = {"Transfer In", "Loan In", "Loan Out", "Transfer Out", "End of Loan", "Player Released"}


def norm(name):
    return "".join(x for x in unicodedata.normalize("NFKD", name.casefold()) if x.isalnum())


# Reviewed single-name announcements, scoped to exact summer rows.
# Still require the same unique player in the club/time index.
SINGLE_NAMES = {
    (53, "Transfer Out", "Beto", "Fiorentina"): "tm:595809",
    (21, "Player Released", "Casemiro", ""): "tm:16306",
    (2, "Transfer Out", "Rodri", "Barcelona"): "tm:357565",
    (2, "Transfer Out", "Savinho", "Spurs"): "tm:743591",
    (29, "Transfer In", "Savio", "Man City"): "tm:743591",
    (41, "Loan Out", "Morato", "West Ham United"): "tm:673492",
    (100, "Transfer In", "Costinha", "Olympiacos"): "espn:274285",
}


def window_name(name):
    # Both clubs publish the ASCII spelling on the summer page.
    return norm("Christian Nørgaard" if name == "Christian Norgaard" else name)


def run(db, apply):
    raw = (ROOT / "pl-summer-2026.html").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    tables = BeautifulSoup(raw.decode(), "html.parser").select("table")
    if len(tables) != 20:
        raise ValueError("incomplete window")
    counts = Counter()
    with db.cursor() as c:
        c.execute("select team_name_cn,min(id) from teams group by 1 having count(*)=1")
        clubs = dict(c.fetchall())
        index = defaultdict(set)
        c.execute("""select distinct team_id,player_name,player_id,kickoff>='2026-06-15' from football_player_games join football_player_sources using(source_key)
        where kickoff>='2025-08-01' and (minutes>0 or started)
        union select team_id,x->>'name',player_id,true from football_live_squads l cross join lateral jsonb_array_elements(case when provider='fpl' then payload else '[]' end)x
        join football_player_sources s on s.source_key=x->>'source_key' where ref='2026-27' and x->>'status'<>'u'""")
        for club, name, uid, after in c:
            index[club, norm(name), after].add(uid)
        c.execute(
            "select source_key,player_id from football_player_sources where source_key=any(%s)",
            (list(SINGLE_NAMES.values()),),
        )
        reviewed = dict(c.fetchall())
        # Only propagate an identity when both clubs published the reciprocal move.
        reciprocal = defaultdict(set)
        c.execute("""select club_id,direction,player_name,other_club,player_id
        from football_window_players where season='2026-summer'""")
        for club, kind, name, other, uid in c:
            other_name = PEERS.get(other)
            peer = clubs.get(ALIASES.get(other_name, other_name))
            if peer and peer != club and kind.endswith((" In", " Out")):
                reverse = kind.split()[0] + (" Out" if kind.endswith(" In") else " In")
                reciprocal[peer, reverse, window_name(name), club].add(uid)
        for table in tables:
            team = NAMES.get(table.find_previous("h3").get_text(strip=True))
            club = clubs.get(ALIASES.get(team, team))
            for row in table.select("tbody tr"):
                name = row.th.get_text(strip=True)
                action, _, other = row.td.get_text(" ", strip=True).partition(" - ")
                action = action.removesuffix(" -")
                if action not in TYPES or not club or not name:
                    counts["invalid"] += 1
                    continue
                values = ("2026-summer", club, action, name, other)
                article = next((a["href"] for a in row.select('a[href^="https://"]')), "")
                candidates = index[club, window_name(name), action.endswith(" In")]
                other_name = PEERS.get(other)
                peer = clubs.get(ALIASES.get(other_name, other_name))
                candidates = candidates | reciprocal[club, action, window_name(name), peer]
                if peer and peer != club and action.endswith((" In", " Out")):
                    candidates = (
                        candidates | index[peer, window_name(name), action.endswith(" Out")]
                    )
                counts["rows"] += 1
                try:
                    if apply:
                        c.execute(
                            "insert into football_window_announcements values %s on conflict do nothing",
                            ((*values, article, digest),),
                        )
                        counts["added"] += c.rowcount
                    if len(candidates) == 1 and (
                        len(name.split()) >= 2
                        or reviewed.get(SINGLE_NAMES.get(values[1:])) in candidates
                    ):
                        counts["matched"] += 1
                        if apply:
                            c.execute(
                                "insert into football_window_players values %s on conflict do nothing",
                                ((*values, next(iter(candidates))),),
                            )
                            counts["linked"] += c.rowcount
                except psycopg2.Error:
                    counts["errors"] += 1
    print(counts, flush=True)
    if counts["errors"]:
        raise RuntimeError("window insert failures")


def prior_departures(db, apply=False):
    """Recover departures of players loaned away last season from older club appearances."""
    history = defaultdict(lambda: defaultdict(set))
    with db.cursor() as c:
        c.execute("""select team_id,player_name,player_id,fixture_id from football_player_games
        join football_player_sources using(source_key)
        where kickoff<'2026-06-15' and minutes>0""")
        for club, name, uid, fixture in c:
            history[club, norm(name)][uid].add(fixture)
        # A release after a loan can have just one prior appearance for
        # the parent club. Require the linked return to that same club too.
        c.execute("""select team_name_cn,min(id) from teams group by 1 having count(*)=1""")
        clubs = dict(c.fetchall())
        returns = defaultdict(set)
        c.execute("""select player_name,other_club,player_id from football_window_players
                     where season='2026-summer' and direction='End of Loan'""")
        for name, parent, uid in c:
            club = PEERS.get(parent)
            returns[clubs.get(ALIASES.get(club, club)), norm(name)].add(uid)
        c.execute("""select season,club_id,direction,player_name,other_club
        from football_window_announcements left join football_window_players
        using(season,club_id,direction,player_name,other_club)
        where season='2026-summer' and player_id is null
        and direction in ('Transfer Out','Loan Out','Player Released')""")
        counts = Counter()
        for row in c.fetchall():
            ids = history[row[1], norm(row[3])]
            if len(row[3].split()) < 2 or len(ids) != 1:
                continue
            if len(next(iter(ids.values()))) < 2 and not (
                row[2] == "Player Released" and returns[row[1], norm(row[3])] == set(ids)
            ):
                continue
            counts[row[3]] += 1
            if apply:
                try:
                    with db:
                        c.execute(
                            "insert into football_window_players values %s on conflict do nothing",
                            ((*row, next(iter(ids))),),
                        )
                        counts["added"] += c.rowcount
                except psycopg2.Error:
                    counts["errors"] += 1
    return counts
