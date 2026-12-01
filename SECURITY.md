# Security policy

## Reporting a vulnerability

Please report security issues privately — do **not** open a public issue.

- Use GitHub's private vulnerability reporting (the *Report a vulnerability*
  button under the **Security** tab), or
- email **mail@emrelutfi.com**.

Include what you found, how to reproduce it, and the impact. Never test against a
system you do not own or are not authorised to test.

## Scope

RepoVerse Engine parses untrusted repositories and, in website mode, fetches
user-supplied URLs server-side. In scope:

- **SSRF.** The website scanner must only ever reach public internet addresses,
  on every request and every redirect hop (`repoverse_engine/security.py`,
  `repoverse_engine/web_scanner.py`). A way to reach a private, loopback,
  link-local or metadata address is a vulnerability.
- **Untrusted input.** Parser crashes, resource exhaustion, or anything that
  escapes read-only analysis of scanned content.
- **Passivity.** The scanner sends only `GET` requests for resources a browser
  would load. A way to make it send anything else is in scope.

## Not a vulnerability

- A scanned site returning `403` or a bot challenge. The scanner reports that
  honestly and does not try to bypass it.
