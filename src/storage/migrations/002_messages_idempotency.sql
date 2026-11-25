-- 002: inbound message idempotency
-- Legacy v1 rows keep NULL; the partial unique index only covers new channel ids.
ALTER TABLE messages ADD COLUMN channel_message_id TEXT;
CREATE UNIQUE INDEX messages_channel_message
    ON messages(channel, channel_message_id)
    WHERE channel_message_id IS NOT NULL;
