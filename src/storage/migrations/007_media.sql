CREATE TABLE media_new (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'image', path TEXT NOT NULL, mime TEXT,
    width INTEGER, height INTEGER, caption TEXT, ocr_text TEXT, hash TEXT,
    created_at TEXT NOT NULL, expires_at TEXT,
    UNIQUE(user_id, hash)
);
INSERT INTO media_new
    SELECT id,user_id,message_id,kind,path,mime,width,height,caption,ocr_text,hash,created_at,expires_at
    FROM media;
DROP TABLE media;
ALTER TABLE media_new RENAME TO media;
CREATE INDEX media_expires ON media(expires_at);
CREATE TRIGGER media_ai AFTER INSERT ON media BEGIN
    INSERT INTO media_fts(rowid, caption, ocr_text) VALUES(new.id, new.caption, new.ocr_text);
END;
CREATE TRIGGER media_ad AFTER DELETE ON media BEGIN
    INSERT INTO media_fts(media_fts, rowid, caption, ocr_text) VALUES('delete', old.id, old.caption, old.ocr_text);
END;
CREATE TRIGGER media_au AFTER UPDATE ON media BEGIN
    INSERT INTO media_fts(media_fts, rowid, caption, ocr_text) VALUES('delete', old.id, old.caption, old.ocr_text);
    INSERT INTO media_fts(rowid, caption, ocr_text) VALUES(new.id, new.caption, new.ocr_text);
END;
INSERT INTO media_fts(media_fts) VALUES('rebuild');

CREATE TABLE message_media (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK(position >= 0),
    PRIMARY KEY(message_id, position)
);
CREATE INDEX message_media_media ON message_media(media_id);
CREATE TRIGGER message_media_owner_insert BEFORE INSERT ON message_media
WHEN (SELECT user_id FROM messages WHERE id=NEW.message_id)
     != (SELECT user_id FROM media WHERE id=NEW.media_id)
BEGIN
    SELECT RAISE(ABORT, 'message and media owners must match');
END;
CREATE TRIGGER message_media_owner_update BEFORE UPDATE ON message_media
WHEN (SELECT user_id FROM messages WHERE id=NEW.message_id)
     != (SELECT user_id FROM media WHERE id=NEW.media_id)
BEGIN
    SELECT RAISE(ABORT, 'message and media owners must match');
END;
INSERT INTO message_media(message_id,media_id,position)
    SELECT message_id,id,ROW_NUMBER() OVER (PARTITION BY message_id ORDER BY id)-1
    FROM media WHERE message_id IS NOT NULL;
