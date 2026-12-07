# File Bridge staging ownership and key-management decision record

## Decision status
Research/design decision only. This record does not authorize production receiver code.

## Security boundary
A normal user-mode MWS process cannot establish a security boundary against arbitrary malicious code running with the same Windows logon identity. Such code can generally access user-scoped DPAPI material, invoke user-accessible signing keys, alter user-writable files/registry state, and interfere with the process. Do not describe a user-scoped secret as protection against same-user malware.
If same-user hostile-process resistance is mandatory, isolate staging authority in a separately installed Windows service under a dedicated service SID/account. The service owns the key, staging directory, generation anchor, and publication handles. User-mode MWS communicates over a narrowly ACLed named pipe; the service validates caller SID and a constrained protocol. This is a larger deployment model and requires an explicit product decision.

## User-mode key-management recommendation
- Generate a cryptographically random 256-bit per-installation HMAC key using the Windows CNG system RNG.
- Protect the key at rest with Windows DPAPI CryptProtectData using CurrentUser protection; do not enable CRYPTPROTECT_LOCAL_MACHINE. Restrict the containing file DACL to that user, SYSTEM, and Administrators, with inheritance disabled.
- Create the key file with create-new semantics inside the pinned MWS state directory. Never silently regenerate when an existing key is unreadable, malformed, or has an unexpected ACL. Fail closed and require explicit operator recovery/reset.
- Unprotect only in memory; never log, serialize, return, or expose key bytes through MCP tools. Best-effort zero mutable buffers on shutdown; Python cannot guarantee complete memory erasure.
- Rotate only through explicit versioned migration: write and verify a new key record, re-seal the ledger, atomically switch active key ID, and retain the prior key only as long as recovery requires. No implicit fallback.
- DPAPI protects at-rest material from other accounts and offline file copying, but does not stop malicious same-user code from invoking DPAPI or using the key.

## Ledger and anti-rollback model
- Authenticate every security-relevant field: installation ID, root ID, generation, transfer ID, relative staging name, lifecycle state, expected byte count/digest, creation/expiry, and file identity metadata.
- Store generation independently from the replaceable ledger. A user-mode candidate is a dedicated HKCU\\Software\\MWS\\FileBridge\\Roots\\<root-id> value with restrictive ACL and write-through update. It detects ledger-only rollback, not a same-user attacker who can modify HKCU. Stronger anti-rollback requires a service boundary or suitable hardware-backed monotonic facility.
- Every state transition is compare-and-swap under the per-root OS lock: verify generation N, write a complete next ledger to a create-new sibling, flush file data, atomically replace, then advance the independent anchor. Recovery between ledger replacement and anchor update accepts only a specifically journaled N/N+1 transition; otherwise quarantine and fail closed. Never trust the highest generation merely because it exists.
- Before publication, hash the actual already-opened no-follow file handle, compare byte count and SHA-256 in constant time, and verify stable volume serial/file ID. Never reopen by path after validation.
- Current Python probe verifies bytes by path for test purposes only. Production must hash the already-opened handle to close the path-replacement gap.

## Creation and recovery protocol
1. Pin configured root and staging directory with retained handles; reject unsupported filesystems and unrecognized reparse tags.
2. Create staging directory and candidate files with restrictive protected DACLs at creation time. Verify owner, exact ACE set, and file type from handles.
3. Acquire the per-root OS lock before ledger or staging mutation. Use handle-relative opens and no-follow flags for every child.
4. Persist RECEIVING metadata before accepting bytes; stream bounded writes to the open handle while computing size/digest; flush file contents.
5. Verify actual handle bytes, expected size/digest, file identity, ACL, owner, and root binding. Advance to VERIFIED under lock.
6. Publish with same-volume handle-relative atomic rename and explicit no-overwrite/replace policy. Never copy/delete as fallback.
7. Record PUBLISHED and issue receipt only after publication. Reconcile a crash between rename and ledger update using destination identity/digest under root lock; if ambiguous, preserve artifacts and require operator review.
8. Recovery deletes only entries whose authenticated ledger record, exact filename, file ID, owner/DACL, regular-file type, and root/staging handles all match. Preserve every unknown artifact.

## Durability limitation
FlushFileBuffers on the staged file plus atomic rename does not prove parent-directory metadata durability across sudden power loss on every Windows filesystem. Do not promise power-loss durability until tested against the supported filesystem/Windows matrix with forced power-loss or equivalent storage fault injection.

## Next validation gates
- Test DPAPI CurrentUser protection, DACL verification, corrupt/unreadable-key fail-closed behavior, and explicit key rotation on supported Windows builds.
- Test independent generation-anchor transitions and crash points between ledger flush, replacement, anchor update, publication rename, and PUBLISHED commit.
- Change digest verification to consume the already-opened file handle and validate volume/file ID; add substitution and mutation races.
- Expand reparse-tag/filesystem coverage and preserve unknown artifacts.
- Decide whether same-user hostile-process resistance is in scope. If yes, prototype the dedicated service boundary before production receiver implementation.

## DPAPI prototype result (2026-12-06)
A Windows-only test probe now exercises CryptProtectData/CryptUnprotectData with CRYPTPROTECT_UI_FORBIDDEN and no CRYPTPROTECT_LOCAL_MACHINE flag. It round-trips a random 256-bit key under the current logon and rejects a tampered protected blob. This proves the API call path works in the current environment; it does not test another Windows account, roaming-profile behavior, backup/restore, key-file DACLs, service identities, or key rotation. The probe is test-only and does not create persistent production key material.


## Generation-anchor crash probe result (2026-12-06)
A Windows-only test probe now exercises a candidate HKCU anchor at `Software\\MWS\\FileBridge\\GenerationAnchorProbe\\<probe-id>`, independently from the replaceable ledger file. Each anchor records the committed generation and ledger SHA-256 plus an optional, exact-shape pending transition (from/to generations, old/new ledger digests, and fixed candidate filename). The probe flushes registry state with `RegFlushKey` and simulates process termination using child processes calling `os._exit` at three boundaries: after candidate-ledger flush but before the pending anchor; after the pending anchor but before ledger replacement; and after ledger replacement but before anchor commit.

Recovery results: (1) pre-journal crash leaves the old ledger/anchor consistent and preserves the unjournaled candidate; (2) a pending journal plus intact old ledger and matching candidate rolls forward; (3) a replaced new ledger plus pending anchor finalizes the anchor; (4) a restored older ledger is rejected against the committed anchor; and (5) a damaged candidate in a pending transition is treated as ambiguous, with both ledger and candidate preserved. The Windows-only test passes.

This validates the ordering/reconciliation model only. It does not verify registry-key ACLs, atomicity/durability under power loss, registry backup/restore rollback, or multi-process CAS/locking. HKCU is writable by the same user and can be rolled back with user-profile state; it detects a ledger-only rollback, not a malicious same-user actor or full-profile rollback. Production must apply an explicit restrictive registry DACL, bind updates to the per-root OS lock, validate exact anchor identity and schema, and use the service/hardware boundary if stronger anti-rollback is required. The probe does not implement production state storage.
