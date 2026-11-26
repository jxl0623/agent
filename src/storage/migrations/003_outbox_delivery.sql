ALTER TABLE outbox ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3);
ALTER TABLE outbox ADD COLUMN last_error TEXT;

CREATE TRIGGER outbox_status_insert BEFORE INSERT ON outbox
WHEN NEW.status NOT IN ('pending', 'sending', 'sent', 'failed', 'missed', 'skipped', 'cancelled')
BEGIN
    SELECT RAISE(ABORT, 'invalid outbox status');
END;

CREATE TRIGGER outbox_status_update BEFORE UPDATE OF status ON outbox
WHEN NEW.status NOT IN ('pending', 'sending', 'sent', 'failed', 'missed', 'skipped', 'cancelled')
BEGIN
    SELECT RAISE(ABORT, 'invalid outbox status');
END;
