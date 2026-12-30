# Reporting a security issue

Contact the repository owner privately. Use **Security → Report a vulnerability** on GitHub if that option is available. Keep sensitive details out of public issues and pull requests.

Include the commit, OS, filesystem and steps to reproduce with a disposable job and a fresh state directory. For source builds, include the Blood version (currently pinned to 0.0.28). Replace real commands, environment values and job output with a minimal example. The journal and commit marker can contain output from the child process.

Ritual assumes a trusted job spec, a trusted parent directory and one local user. See the [execution and storage boundaries](README.md#contracts--trust-boundaries).

## v0.2.0 boundaries

- Protect the spec and its parent. A replacement accepted on SIGHUP can execute arbitrary commands as the daemon user. Removing a job leaves its active children running. Process groups aid cleanup; they provide no sandbox.
- Keep sensitive values in private files. `env_file` uses nonblocking `O_NOFOLLOW` opens and checks type, permissions and the 64 KiB limit on the opened descriptor, both at validation and dispatch. Use `0600` or `0400`. Parent path components must be trusted. Child processes can read and transmit their own environment.
- Jobs with static `env` or `env_file` entries discard both child output previews. Allowlist-only jobs still capture output. Never pass private values in job identifiers, paths, arguments or other metadata. File errors omit contents. Backups can contain older previews and require the same protection as the live state directory.
- Only the daemon loop writes during supervision. Store rotation relies on local atomic rename, directory sync, descriptor locks and a private `0700` directory. CRCs detect accidental corruption. A user able to modify the store can also falsify its history.
