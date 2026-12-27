# Database Connections in `stg` and `prod`

With `ENV=stg` or `ENV=prod`, no request waits for the database without a limit. The
other environments set no limit. Migrations use their own connection and are not limited
either.

## Limits

| What | PostgreSQL | MySQL |
|---|---|---|
| Open a connection and log in | 10 s | 10 s |
| A query that only reads | 30 s, then the server ends it | 30 s, then the server ends it |
| Any other statement | 30 s, then the server ends it | 35 s, then the client gives up |
| Waiting for a lock | 30 s | 30 s |
| An open transaction that does nothing | 5 minutes | no limit |
| No answer at all | about 37 s | 35 s |

A request that reaches a limit gets a `500`, or a `503` from `/health/db`. The next one
gets a working connection.

If no answer to a `COMMIT` arrives, its result is unknown: the data may be saved or not.

The limits are fixed. Split a statement that needs longer into batches, or run it outside
the application.

### MySQL

- When the client gives up, the server may go on with the statement for a while. It is
  not committed.
- `SELECT SLEEP(n)` returns `1` after 30 seconds instead of failing.
- MariaDB has another setting for slow queries (`max_statement_time`), which this template
  does not use. The 35 seconds of the client apply there to reading queries too. MariaDB
  is not tested.

## Connections That Die Without a Word

A NAT gateway or load balancer can drop an idle connection without telling either side.
Before a connection leaves the pool it is therefore checked, and a check without an answer
within 5 seconds renews the whole pool. The request that notices it takes about 5 seconds
longer on MySQL and 7 on PostgreSQL, and then succeeds. On PostgreSQL, each other dead
connection in the pool costs one later request about 2 seconds. If the server does not
answer the new connection either, the request ends with an error after about 15 seconds on
MySQL and 17 on PostgreSQL.

If you see this often, set `DATABASE_POOL_RECYCLE` (seconds) below the idle limit of the
network, so that old connections are replaced without the check. Replacing a dead one
still takes about 2 seconds on PostgreSQL.

This was measured with a proxy that silently discards all data, not with a real NAT
gateway or load balancer.

## Which Process a Connection Belongs To

Each process gives its connections a name: `server_api` (the API and the admin pages),
`worker` or `mcp`. To see them:

```sql
-- PostgreSQL
SELECT application_name, state, count(*) FROM pg_stat_activity GROUP BY 1, 2;
-- MySQL
SELECT attr_value, count(*) FROM performance_schema.session_connect_attrs
WHERE attr_name = 'program_name' GROUP BY 1;
```
