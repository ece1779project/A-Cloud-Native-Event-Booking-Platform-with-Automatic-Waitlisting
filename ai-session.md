# AI Interaction Record

## 1. JWT signing algorithm

**Prompt.** "Explain the security choices in our authentication design and why we need them."

**AI response (trimmed).** "Use Ed25519 rather than HS256. With HS256, any service that can verify a token can also forge one; with Ed25519, a service that only has the public key, such as the WebSocket gateway, can verify but not forge. Also, the server must accept only EdDSA. If it trusts the `alg` header, an attacker can send `alg: none`, or sign with the public key under HS256."

**Useful.** The point about the `alg` header was new to us. If the server lets the token's header choose the verification algorithm, forged tokens can pass. This is a documented class of JWT vulnerability.

**Not applicable.** The argument about the gateway does not match our design. The gateway does not verify JWTs. It accepts a short-lived, single-use ticket issued by the API, so the signing keys are used only by the API.

**Verification.** We kept Ed25519 and restricted decoding to EdDSA. The unit test `test_alg_none_and_hs256_rejected` builds both forged tokens and confirms that the server rejects them.

## 2. Refresh tokens and CSRF

**Prompt.** "Storing only a digest stops attackers who steal the database, but a stolen original token still works, right?"

**AI response (trimmed).** "Yes. The digest only protects against a database leak. The cookie itself is protected by `HttpOnly`, `Secure`, and the same-origin policy. If it is stolen anyway, short lifetimes and rotation limit the damage: if an old refresh token is used again, revoke the whole token family. Only refresh and logout use the cookie, so only they need a CSRF header."

**Useful.** The answer separated the threats clearly. The digest covers a database leak, the cookie attributes cover theft in transit and by scripts, and rotation limits the damage after a theft. It also explained why only the two cookie-authenticated endpoints need a CSRF header.

**Incomplete.** Revoking the family on every reuse is too strict. Two tabs refreshing at the same time, or a client retrying after a lost response, will also present an already-rotated token. Under the suggested rule, these users would be signed out although nothing was stolen.

**Verification.** We added a short grace period after each rotation. Reuse within it returns `409 REFRESH_ALREADY_ROTATED` and leaves the session intact; reuse after it revokes the family. `test_auth_api.py` tests the missing CSRF header (`test_refresh_requires_csrf`), reuse within the grace period (`test_reuse_within_grace_is_409_without_revoking`), and reuse after it (`test_reuse_after_grace_revokes_family`).

## 3. Idempotency alongside locks

**Prompt.** "With locks and a unique index already in place, why do we still need idempotency keys?"

**AI response (trimmed).** "They protect the state, not the request. Suppose a booking succeeds, the response is lost, and the user cancels before the retry arrives. Then the retry books again. Creating an event has no unique constraint at all, so a retry creates a second event."

**Useful.** The lost-response example shows that locks and constraints cannot tell a retry from a new request. The event-creation case shows that management commands need the same protection as bookings.

**Incomplete.** The answer did not cover two cases that the implementation must handle: a key reused with a different request body, and a request that fails before it commits.

**Verification.** We defined both cases:

- A key reused with a different body returns `409 IDEMPOTENCY_CONFLICT`.
- A request that fails before committing stores no result, so the key can be retried.
- Business rejections such as `WAITLIST_REQUIRED` are stored, so a retry receives the original answer.

The integration tests check that concurrent requests with the same key execute once (`test_concurrent_same_key_runs_once`), that a failed request leaves its key reusable (`test_failure_before_receipt_leaves_key_reusable`), and that retrying event creation does not create a second event (`test_create_event_retry_replays_without_second_event`).
