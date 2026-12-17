# Security and privacy

Colab Radar runs on the local user account. Local programs with access to that account are inside its trust boundary. There is no public control server or telemetry. Google sign-in uses a system browser and a temporary loopback callback. The optional management scope can affect all runtimes visible to the account.

## Data handling

- The macOS login Keychain holds the refresh credential and desktop client configuration. Keep your downloaded OAuth JSON outside the checkout. Never share a credential with a model or include it in an issue.
- User state lives under `~/Library/Application Support/Colab Radar/`. Live and simulation databases are separate. They may contain local task IDs, GPU preferences, timestamps, opaque authorization bindings, request IDs, operation names and exact runtime names. Treat these files as private.
- Notifications contain minimal task information. A successful request to the notification service does not confirm that someone saw it. Check lock-screen notification settings as appropriate.
- The official Colab CLI manages its own credentials. Radar runs its `sessions` command with an isolated temporary session file, closed input and a timeout. It stores the resolved CLI path and explicit backend preference for a watch. Install the CLI from a trusted source and keep the account unchanged while watching.
- External assignments are represented by a truncated SHA-256 reference. This stable key is linkable across checks. Only `handoff` displays the actual external identifier. `confirm` reads it on standard input and saves the client-reported memory and time. Neither record is proof of ownership or ongoing training.
- Ordinary Radar views omit credentials, proxy URLs and raw responses. Keep handoff output private. The training client must authenticate independently.
- Agent installation creates a per-user launchd entry under `~/Library/LaunchAgents/` with local paths. A trusted interpreter and a trusted source tree are required. Keep credentials, launchd files and real logs out of Git.
- To stop, first check all live resources, then follow [recovery and removal](docs/google.md#recovery). Removing local files does not release an instance. Keep unresolved state until you have checked the original account.

## Safety limits

Discovery and watch cannot allocate or delete a runtime. For Radar allocations, claim before connecting. Deletion of a Colab runtime is irreversible. A client connecting between the final activity check and deletion may not be visible. Disconnected machines cannot enforce a server-side timer. Do not use the alpha for work that cannot tolerate losing an unclaimed runtime.

Report suspected security issues privately to the maintainer, using a private vulnerability report if enabled. Include a minimal offline example and version information. Do not publicly post credentials, local paths, screenshots, API responses, database files or actual runtime identifiers. Revoke compromised credentials with the provider.
