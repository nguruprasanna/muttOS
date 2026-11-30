-- Creates the MuttOS database and its two login roles.
-- Run as a PostgreSQL superuser with psql variables:
--   -v owner=... -v owner_pw=... -v app=... -v app_pw=... -v db=...
-- Used by the docker postgres init script and by CI.
--
-- Security posture (see docs/tenancy.md):
--   owner: owns every table, runs migrations, may create test databases.
--   app:   runtime role for web + workers. NOT superuser, NOT BYPASSRLS, owns nothing.
--          Row-Level Security therefore always applies to it.
--   owner is a member of app (so tests can `SET ROLE app`); app is NOT a member of owner.

\set ON_ERROR_STOP on

CREATE ROLE :"owner" LOGIN CREATEDB NOSUPERUSER NOCREATEROLE NOBYPASSRLS PASSWORD :'owner_pw';
CREATE ROLE :"app" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT PASSWORD :'app_pw';
GRANT :"app" TO :"owner";

CREATE DATABASE :"db" OWNER :"owner";

\connect :"db"
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"app";
