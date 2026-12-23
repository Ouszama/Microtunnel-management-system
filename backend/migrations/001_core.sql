-- Core tables: users, sessions and one-time links. Passwords and tokens are stored as hashes only.
CREATE TABLE IF NOT EXISTS app_users (
    user_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username VARCHAR(200) NOT NULL UNIQUE,
    email VARCHAR(200),
    full_name VARCHAR(200),
    is_admin BOOLEAN NOT NULL DEFAULT FALSE,
    permissions JSONB NOT NULL DEFAULT '{}',
    password_hash TEXT NOT NULL,            -- pbkdf2-sha256$iterations$salt$hash
    active BOOLEAN NOT NULL DEFAULT TRUE,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_app_users_email ON app_users (lower(email)) WHERE email IS NOT NULL;

CREATE TABLE IF NOT EXISTS app_sessions (
    token_hash VARCHAR(64) PRIMARY KEY,     -- sha256 of the cookie value; the value itself is never stored
    user_id BIGINT NOT NULL REFERENCES app_users(user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_app_sessions_user ON app_sessions (user_id);

-- one-time links: kind 'invite' (new user sets a password) or 'reset' (forgot password)
CREATE TABLE IF NOT EXISTS app_tokens (
    token_hash VARCHAR(64) PRIMARY KEY,     -- sha256 of the link token; the token itself is only in the email
    kind VARCHAR(10) NOT NULL,
    email VARCHAR(200) NOT NULL,
    full_name VARCHAR(200),
    is_admin BOOLEAN NOT NULL DEFAULT FALSE,
    permissions JSONB NOT NULL DEFAULT '{}',
    user_id BIGINT REFERENCES app_users(user_id) ON DELETE CASCADE,
    created_by VARCHAR(200),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_app_tokens_email ON app_tokens (kind, email);
