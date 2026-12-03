-- Galleries: one row per photo message with ⬅️ / ➡️ buttons
CREATE TABLE IF NOT EXISTS galleries (
  chat_id    INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  label      TEXT    NOT NULL,
  is_random  INTEGER NOT NULL DEFAULT 0,
  pins       TEXT    NOT NULL,   -- JSON array of {image, title, topic}
  idx        INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS galleries_created_at ON galleries (created_at);

-- Per-user /random selection
CREATE TABLE IF NOT EXISTS user_state (
  user_id      INTEGER PRIMARY KEY,
  sel          TEXT    NOT NULL DEFAULT '[]',  -- indexes of preset topics
  custom       TEXT    NOT NULL DEFAULT '[]',  -- custom topics
  await_random INTEGER NOT NULL DEFAULT 0
);
