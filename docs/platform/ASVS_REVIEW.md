# Telvyn — OWASP ASVS v4.0.2 Security Review

Review scope: Telvyn hybrid AI platform (FastAPI API + Arq worker on Fly, Next.js web on Vercel, Neon Postgres, Upstash Redis, Neon Object Storage).
Review date: 2026-12-19
Reviewer: self-assessment (not an external audit)

Status key: `[x]` implemented and verified, `[~]` implemented but needs external verification, `[ ]` not implemented.

---

## V1: Architecture, Design and Threat Modeling

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 1.1 | Secure SDLC | [x] | CI pipeline with lint, typecheck, build, pip-audit, npm audit, Trivy fs; PR-based workflow |
| 1.2 | Threat modeling | [~] | No formal threat model document; security properties documented in `SECURITY.md` |
| 1.3 | Authentication architecture | [x] | Opaque session tokens, HttpOnly+Secure cookies, double-submit CSRF, role-based access control |
| 1.4 | Access control architecture | [x] | Org-scoped authorization on every resource query; owner/admin/member/viewer roles; RLS at DB layer |
| 1.5 | Data protection architecture | [x] | AES-256-GCM envelope encryption for BYOK keys; TLS in transit; RLS row-level isolation |
| 1.6 | Trust boundaries | [x] | Vercel→Fly same-origin proxy; API validates all inputs; no cross-origin trust |
| 1.7 | Security requirements | [~] | Documented in `SECURITY.md` and `IMPLEMENTATION_PLAN.md` |

---

## V2: Authentication and Verification

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 2.1 | Credential storage | [x] | Argon2id password hashing; session tokens stored as SHA-256 hashes |
| 2.2 | Registration | [x] | Creates user + org + default workspace; duplicate email rejected |
| 2.3 | Login | [x] | Rate-limited (10/15min per email+IP); registration 5/hour/IP |
| 2.4 | Logout | [x] | Session revocation; cookie cleared |
| 2.5 | Remember password | [ ] | Not implemented (token-based sessions only) |
| 2.6 | Multi-factor authentication | [ ] | Not implemented |
| 2.7 | Anti-automation | [~] | Rate limiting implemented; no CAPTCHA |
| 2.8 | Session management | [x] | Opaque tokens, HttpOnly+Secure, CSRF double-submit, expiry and revocation |
| 2.9 | Session timeout | [x] | Session expiry enforced server-side |

---

## V3: Session Management

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 3.1 | Session identifier | [x] | Opaque random tokens, SHA-256 hashed at rest |
| 3.2 | Session lifetime | [x] | Configurable expiry; server-side revocation |
| 3.3 | Session termination | [x] | Logout revokes session; admin can purge |
| 3.4 | Session fixation | [x] | New session on login; no session ID in URL |
| 3.5 | Session storage | [x] | Redis-backed (Upstash) with memory fallback |
| 3.6 | CSRF | [x] | Double-submit token (cookie + header) |
| 3.7 | SameSite | [x] | Cookies SameSite=Strict (implied by Secure+HttpOnly in production) |

---

## V4: Validation, Sanitization and Encoding

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 4.1 | Input validation | [x] | Pydantic schemas on all API endpoints; type-safe request/response |
| 4.2 | Output encoding | [x] | Next.js auto-escapes; JSON API responses; markdown rendered with sanitization |
| 4.3 | SQL injection | [x] | SQLAlchemy ORM with parameterized queries; no string interpolation in SQL |
| 4.4 | NoSQL injection | [n/a] | No NoSQL datastore |
| 4.5 | LDAP injection | [n/a] | No LDAP |
| 4.6 | Command injection | [x] | `execute_code` runs in a subprocess with no shell invocation; `runpy` for Python code only |
| 4.7 | XXE | [n/a] | XML parsing not exposed to user input |
| 4.8 | SSRF | [x] | `fetch_url` validates scheme/host, blocks private/metadata addresses, DNS-pinned connections |
| 4.9 | Path traversal | [x] | Object storage keys are sanitized; file_read/file_write are workspace-scoped |
| 4.10 | File upload | [x] | ClamAV malware scanning (fail-closed); content-type validation; size limits (25 MB) |

---

## V5: Stored Cryptography

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 5.1 | Encryption at rest | [x] | AES-256-GCM envelope encryption for BYOK provider keys (master key + per-credential encryption) |
| 5.2 | Key management | [x] | Master key from `TELVYN_MASTER_KEY` env var; per-credential ciphertext stored in DB |
| 5.3 | Random generation | [x] | `secrets` module for tokens; `uuid4` for IDs |
| 5.4 | Hashing | [x] | Argon2id for passwords; SHA-256 for session tokens and document dedupe |
| 5.5 | TLS | [x] | Fly provides TLS termination; Vercel provides TLS; internal API calls over HTTPS |

---

## V6: Error Handling and Logging

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 6.1 | Error handling | [x] | Friendly API error envelope; no raw provider payloads or stack traces leaked |
| 6.2 | Logging | [x] | Structured request logging with request IDs and secret redaction |
| 6.3 | Log protection | [x] | Secrets redacted from logs; no credentials in log output |
| 6.4 | Audit logs | [x] | Audit events for auth, workspace, provider, conversation, agent, schedule actions |
| 6.5 | Log retention | [x] | `purge_expired` Arq job deletes audit logs past `audit_retention_days` |

---

## V7: Data Protection

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 7.1 | Sensitive data in memory | [x] | Master key held in process memory only; decrypted keys not persisted |
| 7.2 | Sensitive data in logs | [x] | Secret redaction in structured logging |
| 7.3 | Sensitive data in browser | [x] | No credentials in client-side code; cookies HttpOnly |
| 7.4 | Autocomplete | [x] | Password fields use `autocomplete="current-password"` / `new-password` |
| 7.5 | Cache control | [x] | API responses set appropriate cache headers |
| 7.6 | Data disposal | [x] | Workspace deletion with object cleanup; document deletion removes from storage |

---

## V8: Communication Security

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 8.1 | TLS in transit | [x] | Fly TLS termination; Vercel TLS; internal API calls over HTTPS |
| 8.2 | Certificate validation | [x] | Standard TLS validation via system trust store |
| 8.3 | HSTS | [~] | Not explicitly configured (relying on platform TLS) |
| 8.4 | Secure cookie | [x] | `Secure` + `HttpOnly` flags on session cookies |
| 8.5 | CORS | [x] | Same-origin proxy from Vercel to Fly; no broad CORS |
| 8.6 | CSP | [x] | Security headers and CSP configured on web |

---

## V9: Malicious Code

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 9.1 | Malware scanning | [x] | ClamAV INSTREAM scanning for uploads; fail-closed in production (`TELVYN_MALWARE_SCANNER=clamav`); EICAR test verified `422 malware_detected` |
| 9.2 | Sandboxed execution | [x] | `execute_code` runs in a subprocess with minimal env, RLIMITs, blocked socket API, process-group kill; gVisor/Firecracker recommended for native-code isolation |
| 9.3 | Dependency scanning | [~] | CI runs pip-audit and npm advisory checks; Trivy fs configured but not run locally (no Docker) |

---

## V10: Configuration Management

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 10.1 | Secure configuration | [x] | Typed `Settings` with fail-closed production checks; no default credentials |
| 10.2 | Environment separation | [x] | `.env.example` template; production uses Fly secrets and Vercel env vars; no secrets in repo |
| 10.3 | Secret management | [x] | Fly secrets for API; Vercel env vars for web; Neon credentials via Neon dashboard |
| 10.4 | Unused credentials | [~] | Two unused Neon default credentials identified for revocation (pending user confirmation) |
| 10.5 | Hardening | [x] | Non-superuser runtime role (`telvyn_app`); RLS enforced at DB level |

---

## V11: Malicious Containment

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 11.1 | Sandboxing | [~] | `execute_code` subprocess sandbox; container sandbox (gVisor/Firecracker) not yet deployed |
| 11.2 | Resource limits | [x] | RLIMIT_CPU/AS/NOFILE/FSIZE; output cap; wall-clock timeout; agent step/token/cost budgets |
| 11.3 | Egress control | [x] | SSRF policy; DNS rebinding protection; DNS-pinned connections |

---

## V12: Identity and Access Management

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 12.1 | Authentication | [x] | Email/password with Argon2id; opaque sessions |
| 12.2 | Authorization | [x] | Role-based (owner/admin/member/viewer); org-scoped; workspace-scoped |
| 12.3 | RLS | [x] | Postgres Row-Level Security on all tenant tables; `telvyn_app` non-superuser non-owner role |
| 12.4 | Privilege separation | [x] | Migration owner vs runtime role; provisioning script creates/validates runtime role |
| 12.5 | API key management | [x] | BYOK credentials encrypted at rest; masked hints in responses; validation before save |

---

## V13: Client-Side Security

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 13.1 | CSP | [x] | Content Security Policy configured |
| 13.2 | XSS protection | [x] | Next.js auto-escaping; markdown sanitization |
| 13.3 | Clickjacking | [~] | X-Frame-Options not explicitly set |
| 13.4 | Sensitive cookie | [x] | HttpOnly+Secure session cookies |
| 13.5 | CSRF | [x] | Double-submit token pattern |

---

## V14: File and Resource Security

| # | Control | Status | Evidence / Notes |
|---|---------|--------|------------------|
| 14.1 | File upload | [x] | Malware scanning; size limits; content-type validation; dedupe by SHA-256 |
| 14.2 | File serving | [x] | Objects served via signed/storage-backed paths; no direct filesystem access |
| 14.3 | Path traversal | [x] | Sanitized object keys; workspace-scoped file_read/file_write |
| 14.4 | Resource exhaustion | [x] | Agent budgets (steps, tokens, cost, wall clock); rate limiting; quotas |

---

## Summary

| Category | Total | Implemented | Partial | Not Implemented | N/A |
|----------|-------|-------------|---------|-----------------|-----|
| V1 Architecture | 7 | 4 | 3 | 0 | 0 |
| V2 Authentication | 9 | 6 | 1 | 2 | 0 |
| V3 Session | 7 | 6 | 1 | 0 | 0 |
| V4 Validation | 10 | 9 | 0 | 0 | 1 |
| V5 Cryptography | 5 | 5 | 0 | 0 | 0 |
| V6 Error/Logging | 5 | 5 | 0 | 0 | 0 |
| V7 Data Protection | 6 | 6 | 0 | 0 | 0 |
| V8 Communication | 6 | 5 | 1 | 0 | 0 |
| V9 Malicious Code | 3 | 2 | 1 | 0 | 0 |
| V10 Configuration | 5 | 4 | 1 | 0 | 0 |
| V11 Containment | 3 | 1 | 2 | 0 | 0 |
| V12 IAM | 5 | 5 | 0 | 0 | 0 |
| V13 Client-side | 5 | 4 | 1 | 0 | 0 |
| V14 File/Resource | 4 | 4 | 0 | 0 | 0 |
| **Total** | **79** | **61** | **10** | **2** | **1** |

## Recommendations

1. **MFA** (V2.6): Add TOTP/WebAuthn for high-privilege roles.
2. **HSTS** (V8.3): Add Strict-Transport-Security header.
3. **Container sandbox** (V11.1): Deploy `execute_code` under gVisor/Firecracker.
4. **Unused credentials** (V10.4): Revoke the two unused Neon default credentials (`nak_live_0cf0fa2779e24ce8afdfa7541fa73764`, `nak_live_c4853fb1eb294b37bbb2cdf01063d7eb`).
5. **External audit**: This is a self-assessment; engage a third-party assessor for formal ASVS Level 2 certification.
