-- Run against the private MySQL schema after applying the tracker schema there.
CREATE TABLE IF NOT EXISTS accounts (
  user_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
  username VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
  password_hash VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  CONSTRAINT fk_accounts_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS account_sessions (
  token_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
  user_id BIGINT UNSIGNED NOT NULL,
  expires_at BIGINT UNSIGNED NOT NULL,
  KEY idx_account_sessions_user (user_id),
  KEY idx_account_sessions_expiry (expires_at),
  CONSTRAINT fk_account_sessions_account FOREIGN KEY (user_id) REFERENCES accounts(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS account_recovery_codes (
  user_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
  code_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  CONSTRAINT fk_account_recovery_codes_account FOREIGN KEY (user_id) REFERENCES accounts(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS account_rate_limits (
  bucket VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
  attempts INT UNSIGNED NOT NULL,
  expires_at BIGINT UNSIGNED NOT NULL,
  KEY idx_account_rate_limits_expiry (expires_at)
) ENGINE=InnoDB;
