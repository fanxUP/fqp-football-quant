-- Synthetic identities use reserved negative IDs. Never import live records.
DO $$
BEGIN
 IF current_database() NOT IN ('fqp_dev','fqp_test') OR current_user <> current_database()
    OR inet_server_addr() IS NOT NULL OR current_setting('port') <>
      (CASE current_database() WHEN 'fqp_dev' THEN '55431' ELSE '55432' END) THEN
    RAISE EXCEPTION 'Private sandbox required';
 END IF;
END $$;

INSERT INTO teams(id,team_code,team_name_cn)
SELECT -i,'demo-'||i,'样本队'||i FROM generate_series(1,8) i ON CONFLICT DO NOTHING;
INSERT INTO football_fixtures(id)
SELECT -i FROM generate_series(1,32) i ON CONFLICT DO NOTHING;
CREATE TEMP VIEW samples AS
SELECT i, timestamp '2026-10-05 18:00' + (i-1)*interval '1 day' AS kickoff,
       1+i%8 AS h, 1+(i+1+i/8)%8 AS a FROM generate_series(1,32) i;

INSERT INTO football_cross_results
(fixture_id,titan,competition,source_file,kickoff,home,away,home_name,away_name,hg,ag,hh,ah,neutral)
SELECT -i,'demo-'||i,'样本联赛','synthetic',kickoff,-h,-a,'样本队'||h,'样本队'||a,
 i%4,i%3,0,0,i%6=0 FROM samples WHERE i<=24 ON CONFLICT DO NOTHING;
INSERT INTO official_matches
(id,business_date,official_match_code,source_match_id,league_name,home_team_name,
 away_team_name,kickoff_time,sale_stop_time,match_status)
SELECT -i,kickoff::date,'周'||substr('一二三四五六日',1+(i-1)%7,1)||lpad(i::text,3,'0'),
 'demo-'||i,'样本联赛','样本队'||h,'样本队'||a,kickoff,
 CASE WHEN i<>32 THEN kickoff-interval '5 minutes' END,
 CASE WHEN i<=24 THEN 'finished' ELSE 'scheduled' END
FROM samples WHERE i>16 ON CONFLICT DO NOTHING;
INSERT INTO football_fixture_source_links(source_name,id_system,source_match_id,fixture_id,evidence)
SELECT 'sporttery','jc.matchId','demo-'||i,-i,'{"synthetic":true}' FROM samples
WHERE i>16 ON CONFLICT DO NOTHING;

INSERT INTO official_results
(id,match_id,half_home_goals,half_away_goals,full_home_goals,full_away_goals,
 spf_result,result_status,official_publish_time)
SELECT -i,-i,0,0,i%4,i%3,CASE WHEN i%4>i%3 THEN '3' WHEN i%4=i%3 THEN '1' ELSE '0' END,
 'confirmed',kickoff+interval '2 hours' FROM samples WHERE i BETWEEN 17 AND 24
ON CONFLICT DO NOTHING;

-- Two pre-match quotes per selection. The last two fixtures intentionally lack prices.
INSERT INTO official_odds_snapshots
(id,match_id,snapshot_time,play_type,option_code,option_name,sp_value,raw_json)
SELECT -(i*100+phase*10+code),-i,kickoff-(24-23*phase)*interval '1 hour',
 'spf',code::text,label,price+phase*change,'{"synthetic":true}'
FROM samples CROSS JOIN generate_series(0,1) phase
CROSS JOIN (VALUES (3,'主胜',1.95,-0.05),(1,'平局',3.1,0.1),(0,'客胜',3.6,0.05))
AS prices(code,label,price,change) WHERE i BETWEEN 17 AND 30 ON CONFLICT DO NOTHING;
