-- Login accounts in Supabase Auth, one per seed customer (SPEC M-5, D-27).
-- Run as the admin login with psql, after seed.sql, in the same transaction (./run.sh reset).
--
-- Customers log in with Supabase Auth, which signs a token carrying their email. The MCP
-- Toolbox verifies that token and takes the email from it, so the email always comes from
-- a real login. Passwords are the synthetic seed passwords; never copy this pattern.
--
-- Only accounts tagged {"seed": true}, or with a seed customer's email, are replaced.
-- Deleting a user also deletes its identity row (foreign key ON DELETE CASCADE).

DELETE FROM auth.users
WHERE raw_app_meta_data ->> 'seed' = 'true'
   OR email IN (SELECT email FROM public.users);

WITH new_users AS (
  INSERT INTO auth.users (
    instance_id, id, aud, role, email, encrypted_password, email_confirmed_at,
    raw_app_meta_data, raw_user_meta_data, created_at, updated_at,
    -- Supabase Auth expects these as empty strings, not NULL, or login fails.
    confirmation_token, email_change, email_change_token_new, recovery_token)
  SELECT
    '00000000-0000-0000-0000-000000000000', gen_random_uuid(), 'authenticated', 'authenticated',
    u.email, extensions.crypt(u.password, extensions.gen_salt('bf')), now(),
    '{"provider": "email", "providers": ["email"], "seed": true}',
    jsonb_build_object('full_name', u.full_name), now(), now(),
    '', '', '', ''
  FROM public.users u
  RETURNING id, email
)
INSERT INTO auth.identities (
  id, user_id, provider_id, identity_data, provider, last_sign_in_at, created_at, updated_at)
SELECT
  gen_random_uuid(), id, id::text,
  jsonb_build_object('sub', id::text, 'email', email, 'email_verified', true),
  'email', now(), now(), now()
FROM new_users;
