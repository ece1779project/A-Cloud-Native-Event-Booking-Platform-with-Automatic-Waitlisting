# AI Interaction Record

## 1. JWT signing algorithm

**Prompt.** "Explain the security choices in our authentication design and why we need them."

**AI response (trimmed).** "Use Ed25519 rather than HS256. With HS256, any service that can verify a token can also forge one; with Ed25519, a service that only has the public key, such as the WebSocket gateway, can verify but not forge. Also, the server must accept only EdDSA. If it trusts the `alg` header, an attacker can send `alg: none`, or sign with the public key under HS256."

**What was useful.** The warning about the `alg` header. Trusting it is a known JWT vulnerability that we had not considered.

**What was not applicable.** The argument about the gateway. Our gateway does not verify JWTs. It accepts a short-lived, single-use ticket issued by the API, so only the API reads the keys.

**How we verified or modified it.** We kept Ed25519 for its other benefits and fixed the accepted algorithm to EdDSA. `test_alg_none_and_hs256_rejected` builds both forged tokens and checks that they are rejected.

## 2. Refresh tokens and CSRF

**Prompt.** "Storing only a digest stops attackers who steal the database, but a stolen original token still works, right?"

**AI response (trimmed).** "Yes. The digest only protects against a database leak. The cookie itself is protected by `HttpOnly`, `Secure`, and the same-origin policy. If it is stolen anyway, short lifetimes and rotation limit the damage: if an old refresh token is used again, revoke the whole token family. Only refresh and logout use the cookie, so only they need a CSRF header."

**What was useful.** It made clear which layer stops which attack, and why the CSRF header is needed on only two endpoints.

**What was incomplete.** Revoking on every reuse is too strict. Two browser tabs can refresh at the same moment, or a client can retry after a lost response. Both send an old token, and the user would be signed out for no reason.

**How we verified or modified it.** We added a short grace period: reuse inside it returns `409` without revoking, and reuse after it revokes the family. Three tests in `test_auth_api.py` cover these cases: `test_refresh_requires_csrf`, `test_reuse_within_grace_is_409_without_revoking`, and `test_reuse_after_grace_revokes_family`.

## 3. Idempotency alongside locks

**Prompt.** "With locks and a unique index already in place, why do we still need idempotency keys?"

**AI response (trimmed).** "They protect the state, not the request. Suppose a booking succeeds, the response is lost, and the user cancels before the retry arrives. Then the retry books again. Creating an event has no unique constraint at all, so a retry creates a second event."

**What was useful.** The lost-response example. It showed that idempotency is needed for management commands too, not only bookings.

**What was incomplete.** The answer did not say what to do when a key is reused with a different request body, or when a request fails before finishing.

**How we verified or modified it.**

- A reused key with a different body returns `409 IDEMPOTENCY_CONFLICT`.
- A request that fails before committing stores no result, so the client can retry with the same key.
- Business rejections such as `WAITLIST_REQUIRED` are stored, so a retry gets the same answer.
- Tests check that concurrent requests with one key run once (`test_concurrent_same_key_runs_once`), that a failed request leaves its key reusable (`test_failure_before_receipt_leaves_key_reusable`), and that a retried event creation does not create a second event (`test_create_event_retry_replays_without_second_event`).
