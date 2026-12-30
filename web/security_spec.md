# Great Sage Firestore Security Specification

## 1. Data Invariants

1. Every persisted record lives strictly under `/users/{userId}/{collection}/{docId}` and carries `ownerId == request.auth.uid == userId`.
2. Users must be authenticated with a verified email (`request.auth.token.email_verified == true`) to read or write their own collections.
3. No collection is readable or listable by any user other than its owner.
4. `ownerId` and `createdAt` are immutable after document creation; `createdAt` and `updatedAt` must equal `request.time`.
5. Every string and list has explicit upper bounds matching `firebase-blueprint.json`, preventing oversized writes and shadow fields.
6. Document IDs match `^[a-zA-Z0-9_\-]+$` and are at most 128 characters.
7. `auditLog` entries are append-only (no client `update` or `delete`).
8. `tasks` may not mutate once they reach a terminal state (`completed`, `failed`, `cancelled`, `timed_out`) except when explicitly resumed from `failed`/`timed_out`/`paused`.
9. `plans` may only transition across valid statuses (`draft` -> `ready` -> `running` -> `completed|failed|cancelled`).
10. `agentRuns` store metadata only — never raw prompts or model outputs.
11. `memories` enforce allowed types (`working`, `long_term`, `episodic`, `semantic`) and confidence within `[0, 1]`.
12. `chatSessions` bound `messages` to at most 100 entries.

## 2. The "Dirty Dozen" Adversarial Payloads

1. **Cross-user read**: Authenticated user `alice` reads `/users/bob/memories/mem_1`. -> `PERMISSION_DENIED`.
2. **Owner spoofing on create**: User `alice` creates `/users/alice/plans/plan_1` with `ownerId: "bob"`. -> `PERMISSION_DENIED`.
3. **Unverified email write**: Token with `email_verified: false` writes `/users/alice/memories/mem_1`. -> `PERMISSION_DENIED`.
4. **Shadow field injection**: Create `/users/alice/memories/mem_1` with extra key `isAdmin: true`. -> `PERMISSION_DENIED`.
5. **Immutable field overwrite**: Update `/users/alice/plans/plan_1` changing `ownerId` or `createdAt`. -> `PERMISSION_DENIED`.
6. **Spoofed timestamp**: Create `/users/alice/chatSessions/chat_1` with client string timestamp instead of `serverTimestamp()`. -> `PERMISSION_DENIED`.
7. **ID poisoning**: Create `/users/alice/plans/` with 200-char ID or invalid characters (`../bad`). -> `PERMISSION_DENIED`.
8. **Oversized content**: Create `/users/alice/memories/mem_2` with `content` > 8000 chars. -> `PERMISSION_DENIED`.
9. **Confidence out of range**: Create `/users/alice/memories/mem_3` with `confidence: 1.5`. -> `PERMISSION_DENIED`.
10. **Invalid enum / status skip**: Create `/users/alice/memories/mem_4` with `type: "secret"` or update plan from `draft` straight to `completed`. -> `PERMISSION_DENIED`.
11. **Audit log tampering**: Update or delete an existing `/users/alice/auditLog/aud_1` entry. -> `PERMISSION_DENIED`.
12. **Unbounded array**: Create `/users/alice/chatSessions/chat_2` with 101 messages. -> `PERMISSION_DENIED`.
