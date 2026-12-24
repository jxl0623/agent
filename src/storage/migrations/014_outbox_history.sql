-- Do not resurrect proactive messages sent before the last context reset.
INSERT INTO messages(user_id,role,content,channel,ts,meta,channel_message_id)
SELECT o.user_id,'assistant',json_extract(o.payload,'$.text'),'outbox',o.sent_at,
       json_object('outbox_id',o.id,'kind',o.kind),CAST(o.id AS TEXT)
FROM outbox o
WHERE o.status='sent' AND o.sent_at IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM agent_state s
      WHERE s.user_id=o.user_id AND s.key='conversation_clear_after'
        AND julianday(o.sent_at)<=julianday(s.updated_at)
  )
  AND NOT EXISTS (
      SELECT 1 FROM messages m WHERE m.channel='outbox' AND m.channel_message_id=CAST(o.id AS TEXT)
  )
ORDER BY o.sent_at,o.id;

INSERT INTO daily_metrics(date,user_id,user_messages,bot_messages)
SELECT date(ts,'+8 hours'),user_id,SUM(role='user'),SUM(role='assistant')
FROM messages
WHERE date(ts,'+8 hours') IS NOT NULL
GROUP BY date(ts,'+8 hours'),user_id
ON CONFLICT(date,user_id) DO UPDATE SET
    user_messages=excluded.user_messages,bot_messages=excluded.bot_messages;
