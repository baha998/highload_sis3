WITH candidates AS (
 SELECT id FROM outbox WHERE processed_at IS NULL AND available_at<=statement_timestamp()
 AND (leased_until IS NULL OR leased_until<=statement_timestamp())
 ORDER BY id LIMIT 100 FOR UPDATE SKIP LOCKED
), leased AS (
 UPDATE outbox o SET lease_token=gen_random_uuid(), leased_until=statement_timestamp()+interval '15 seconds', attempts=attempts+1
 FROM candidates c WHERE o.id=c.id RETURNING o.id,o.lease_token,o.payload
)
SELECT coalesce(jsonb_agg(jsonb_build_object('id',id,'token',lease_token)),'[]')::text AS claims,
       coalesce(sum(octet_length(payload::text)),0) AS payload_bytes FROM leased \gset
UPDATE outbox o SET processed_at=statement_timestamp(),lease_token=NULL,leased_until=NULL
FROM jsonb_to_recordset(:claims::jsonb) AS claim(id bigint,token uuid)
WHERE o.id=claim.id AND o.lease_token=claim.token;
