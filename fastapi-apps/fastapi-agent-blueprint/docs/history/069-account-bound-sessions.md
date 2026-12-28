# 069. Account-Bound Tokens and Sessions — A Digest of the Current Credential

- Status: Accepted
- Date: 2026-12-27
- Record type: contemporaneous
- Decision evidence: approved by the owner on 2026-12-27.
- Amends: [ADR 049](049-admin-identity-realm-separation.md). It adds the claim `crd` to the canonical claim set (IC-153-4) and the key `credential` to the admin session (IC-155-1, ADR049-G5). The rest of ADR 049 stays in force.

## Summary

Access tokens, refresh tokens and admin browser sessions carry a keyed digest of the
account's stored password hash. Every use compares it with the account as it is now. A
password change therefore ends all of them, and none of them can belong to a different
account that has the same ID.

## Background

- **Trigger.** A token names its account only by `sub`, and an admin session only by
  `user_id`. Both hold a database ID.
- **IDs are not unique over time.** A database can give an ID to a second row, for
  example after a deletion, a restore or an import.
- **A password change should end everything that was signed in before it**, in both
  realms.
- **Decision type:** upfront design, checked with a prototype on SQLite, PostgreSQL and
  MySQL.

## Problem

1. A token or session must stop working when the account it was issued to is gone, even
   if another account now has that ID.
2. A password change must end what was signed in with the old password.
3. Neither may cost another query per request, or a migration.

## Alternatives Considered

- **Digest of the stored password hash (selected).** bcrypt salts every hash, so the
  digest differs between accounts and after each change. The account row is already read
  on every request. It needs no column.
- **A random per-account stamp or a version counter in a new column.** It could also end
  sessions without a password change. It needs a migration in both realms, and every
  path that sets a password must remember to change it. A counter does not tell two
  accounts with the same ID apart.
- **IDs that are never given twice, such as UUID keys.** It solves only the first
  problem, and it needs a migration of every table that refers to an account.
- **Comparing `iat` with the creation time of the account.** Token times have a resolution
  of one second, and clocks differ between hosts. It does not cover a password change.

## Decision

1. `credential_digest(hashed_password, key=...)` in `src/_core/common/security.py` is
   an HMAC-SHA256 of the stored hash.
2. Tokens of both realms carry it as the required claim `crd`, keyed with the signing
   secret of the realm. Code that resolves `sub` to an account calls
   `JwtTokenCodec.matches_credential` before it returns the account.
3. The admin session stores it as `credential`, keyed with `ADMIN_STORAGE_SECRET`.
   `refresh_session()` compares it on every page load.
4. A missing or different value means signed out. There is no transition period in which
   values without it are accepted.

## Rationale

- **A mismatch looks like any other invalid token** (`INVALID_TOKEN`). The caller does not
  learn whether the account changed or was replaced.
- **The digest is keyed.** A token payload is readable by its holder and the session file
  by whoever can read the server's storage. Neither can test guesses against the digest
  without the key.
- **No transition period.** While values without the digest are accepted, neither
  requirement above is met, and that would last as long as a refresh token lives.

### Self-check
- [x] Does this decision address the root cause, not just the symptom? — Tokens and
  sessions are tied to the credential itself, not only to an ID.
- [x] Is this the right approach for the current project scale? — One function, one claim
  and one session key, without a migration or another query.
- [x] Will a reader understand "why" 6 months from now without extra context? — The
  alternatives and what ruled them out are recorded.
- [x] Am I recording the decision process, or justifying a conclusion? — The alternatives
  were compared before the code was written.

## Consequences

- **ADR069-G1 (durable-domain)** — Code that resolves `sub` or a stored session's ID to an
  account MUST compare the credential digest before it trusts the account.
- **ADR069-G2 (durable-domain)** — A missing digest is a refusal. No path may accept a
  token or session without it.
- **Everyone signs in once after the upgrade**, customers and admins.
- **Rolling deploys.** While old and new processes run side by side, a token or session
  made by an old process is refused by a new one. Finish the rollout quickly, or expect
  repeated sign-ins during it.
- **A password change signs the account out everywhere**, including the browser that made
  the change.
- **Any new hash ends the sessions.** Code that hashes a password again without changing
  it, for example to raise the bcrypt cost at login, must issue the new tokens after it
  stores the new hash.
- **Changing `ADMIN_STORAGE_SECRET` ends all admin sessions.** It already did, because it
  also signs the session cookie.
- **An account without a password needs its own value.** An external identity provider
  (ADR 049, D6) has no stored hash. That extension must supply something else that is
  unique per account and changes when its sessions should end.
