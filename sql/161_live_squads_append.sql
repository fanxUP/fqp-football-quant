DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
   GRANT INSERT(provider,ref,team_id,kickoff,payload,digest)
   ON public.football_live_squads TO fqp;
 END IF;
END $$;
