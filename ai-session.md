# AI Interaction Record

## 1. JWT signing algorithm

### Prompt

"Explain the security choices in our authentication design and why we need them."

### AI Response

(Trimmed) "Use Ed25519 rather than HS256. With HS256, any service that can verify a token can also forge one; with Ed25519, a service that only has the public key, such as the WebSocket gateway, can verify but not forge. Also, the server must accept only EdDSA. If it trusts the `alg` header, an attacker can send `alg: none`, or sign with the public key under HS256."

### What Our Team Did With It

- **Useful:** The point about the `alg` header was new to us. If the server lets the token's header choose the verification algorithm, forged tokens can pass. This is a documented class of JWT vulnerability.
- **Not applicable:** The argument about the gateway does not match our design. The gateway does not verify JWTs. It accepts a short-lived, single-use ticket issued by the API, so the signing keys are used only by the API.
- **Verified:** We kept Ed25519 and restricted decoding to EdDSA. The unit test `test_alg_none_and_hs256_rejected` builds both forged tokens and confirms that the server rejects them.

## 2. Refresh tokens and CSRF

### Prompt

"Storing only a digest stops attackers who steal the database, but a stolen original token still works, right?"

### AI Response

(Trimmed) "Yes. The digest only protects against a database leak. The cookie itself is protected by `HttpOnly`, `Secure`, and the same-origin policy. If it is stolen anyway, short lifetimes and rotation limit the damage: if an old refresh token is used again, revoke the whole token family. Only refresh and logout use the cookie, so only they need a CSRF header."

### What Our Team Did With It

- **Useful:** The answer separated the threats clearly. The digest covers a database leak, the cookie attributes cover theft in transit and by scripts, and rotation limits the damage after a theft. It also explained why only the two cookie-authenticated endpoints need a CSRF header.
- **Incomplete:** Revoking the family on every reuse is too strict. Two tabs refreshing at the same time, or a client retrying after a lost response, will also present an already-rotated token. Under the suggested rule, these users would be signed out although nothing was stolen.
- **Modified and verified:** We added a short grace period after each rotation. Reuse within it returns `409 REFRESH_ALREADY_ROTATED` and leaves the session intact; reuse after it revokes the family. `test_auth_api.py` tests the missing CSRF header (`test_refresh_requires_csrf`), reuse within the grace period (`test_reuse_within_grace_is_409_without_revoking`), and reuse after it (`test_reuse_after_grace_revokes_family`).

## 3. Idempotency alongside locks

### Prompt

"With locks and a unique index already in place, why do we still need idempotency keys?"

### AI Response

(Trimmed) "They protect the state, not the request. Suppose a booking succeeds, the response is lost, and the user cancels before the retry arrives. Then the retry books again. Creating an event has no unique constraint at all, so a retry creates a second event."

### What Our Team Did With It

- **Useful:** The lost-response example shows that locks and constraints cannot tell a retry from a new request. The event-creation case shows that management commands need the same protection as bookings.
- **Incomplete:** The answer did not cover two cases that the implementation must handle: a key reused with a different request body, and a request that fails before it commits.
- **Modified and verified:** A key reused with a different body now returns `409 IDEMPOTENCY_CONFLICT`. A request that fails before committing stores no result, so the key can be retried, while business rejections such as `WAITLIST_REQUIRED` are stored so a retry receives the original answer. Integration tests check that concurrent requests with the same key execute once (`test_concurrent_same_key_runs_once`), that a failed request leaves its key reusable (`test_failure_before_receipt_leaves_key_reusable`), and that retrying event creation does not create a second event (`test_create_event_retry_replays_without_second_event`).

## 4. Database failure and backup

### Prompt

"Read our code and documents. If PostgreSQL fails, does the whole system go down? What protections do we have, and what should we add?"

### AI Response

(Trimmed) "Not entirely. Short restarts and dropped connections recover on their own: the StatefulSet keeps the data on a PVC, the connection pool uses `pool_pre_ping`, and the worker backs off and rescans. But PostgreSQL is a single instance with no standby and no backup. If the volume is lost or data is deleted by mistake, it cannot be recovered. I recommend CloudNativePG: three instances on three nodes, synchronous replication, automatic failover, and WAL archiving with daily backups to DigitalOcean Spaces. The managed DigitalOcean database with a standby would cost about $260 per month. CloudNativePG costs about $55 more per month if the cluster grows from one node to three, but it replaces the PostgreSQL StatefulSet, so the PRD would need to change."

### What Our Team Did With It

- **Useful:** The failure analysis showed us the real gap. Restarts were already handled, but losing the volume or deleting data by mistake would lose everything.
- **Not applicable:** CloudNativePG solved a bigger problem than we had. It added about $55 per month, broke our PRD requirement of a StatefulSet with a PVC, and was too much work for the time left. The AI also said its prices were estimated from memory, so we did not rely on them as exact figures.
- **Replaced and verified:** We kept the single StatefulSet and added hourly `pg_dump` backups to DigitalOcean Spaces for about $5 per month, a daily restore drill, restore and promote commands, and alerts for failed backups and drills. We accepted manual recovery and up to about one hour of lost data. We tested it locally by damaging data, restoring the latest backup, and comparing checksums.
