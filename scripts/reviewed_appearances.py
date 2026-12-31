"""Version-specific corrections to estimated minutes, leaving the source intact."""


def reviewed_appearances(fid, digest, apps):
    # ESPN 760631 marks Walsh unused despite its 45' substitution and 78' shot.
    # Opta 39ty0oz3jlev0ot60kp8txhxw confirms #23 started and #8 was on the bench.
    if fid != 6144 or digest != "6a1fbc673f846b1b814e805565f828d8d7b5b3399b4a20b6f3d727969b2483c9":
        return apps
    rows = apps["players"]
    outgoing = dict(side="away", player_id="espn:175323", player_name="George Saville", minutes=90)
    if rows.count(outgoing) != 1 or any(p["player_id"] == "espn:16040" for p in rows):
        return apps
    adjusted = [dict(p, minutes=45) if p == outgoing else p for p in rows]
    adjusted.append(dict(side="away", player_id="espn:16040", player_name="Liam Walsh", minutes=45))
    return dict(apps, players=adjusted)
