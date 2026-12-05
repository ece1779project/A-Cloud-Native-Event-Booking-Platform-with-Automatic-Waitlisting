# AI Interaction Record

## 1. JWT signing algorithm

**Prompt.** "Explain the security choices in our authentication design and why we need them."

**AI response.** "Use Ed25519 rather than HS256, so that only the holder of the private key can issue tokens. Also, the server must accept only EdDSA. If it trusts the `alg` header, an attacker can send `alg: none`, or sign with the public key under HS256."

**What we did.** We fixed the accepted algorithm to EdDSA. `test_alg_none_and_hs256_rejected` checks that both attacks are rejected.

## 2. Refresh tokens and CSRF

**Prompt.** "Storing only a digest stops attackers who steal the database, but a stolen original token still works, right?"

**AI response.** "Yes. The digest only protects against a database leak. The cookie itself is protected by `HttpOnly`, `Secure`, and the same-origin policy. If it is stolen anyway, short lifetimes and reuse detection limit the damage. Only refresh and logout use the cookie, so only they need a CSRF header."

**What we did.** We kept the layered design. Tests in `test_auth_api.py` cover a missing CSRF header and token reuse.

## 3. Idempotency alongside locks

**Prompt.** "With locks and a unique index already in place, why do we still need idempotency keys?"

**AI response.** "They protect the state, not the request. Suppose a booking succeeds, the response is lost, and the user cancels before the retry arrives. Then the retry books again. Creating an event has no unique constraint at all."

**What we did.** Every command that changes data, including management commands, requires an `Idempotency-Key`. Tests check that concurrent requests with the same key run once and that a retried event creation does not create a second event.
