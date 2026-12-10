-- Idempotent PostgreSQL role bootstrap for ORIGIN by MOKU — CUTX.
-- Separates DDL ownership (`cutx_migrator`) from runtime DML (`cutx_app`, NOBYPASSRLS)
-- so PostgreSQL Row-Level Security policies are strictly enforced at runtime.
--
-- In production, rotate passwords immediately after provisioning via:
--   ALTER ROLE cutx_migrator WITH PASSWORD '<strong-secret>';
--   ALTER ROLE cutx_app WITH PASSWORD '<strong-secret>';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cutx_migrator') THEN
        CREATE ROLE cutx_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
            PASSWORD 'change_this_migrator_password';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cutx_app') THEN
        CREATE ROLE cutx_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
            PASSWORD 'change_this_app_password';
    END IF;
END
$$;

-- Allow cutx_migrator to own and run migrations in the public schema
GRANT CONNECT ON DATABASE cutx_db TO cutx_migrator, cutx_app;
GRANT USAGE, CREATE ON SCHEMA public TO cutx_migrator;
GRANT USAGE ON SCHEMA public TO cutx_app;

-- Grant DML on any existing objects to cutx_app
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO cutx_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO cutx_app;

-- Ensure tables/sequences created by future migrations under cutx_migrator
-- are automatically accessible (DML only, still subject to RLS) by cutx_app
ALTER DEFAULT PRIVILEGES FOR ROLE cutx_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO cutx_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cutx_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO cutx_app;
