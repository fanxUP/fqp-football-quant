-- Sales refresh reads archived vectors. Only the archive writer may append.
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
   GRANT SELECT ON public.football_fixture_forecasts TO fqp;
 END IF;
END $$;
