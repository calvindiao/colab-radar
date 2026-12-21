# Security and privacy

Colab Radar runs on the local user account. Local programs with access to that account are inside its trust boundary. There is no public control server or telemetry. Google sign-in uses a system browser and a temporary loopback callback. The optional management scope can affect all runtimes visible to the account.

## Data handling

- The macOS login Keychain holds the refresh credential and desktop client configuration. Keep your downloaded OAuth JSON outside the checkout. Never share a credential with a model or include it in an issue.
- User state lives under `~/Library/Application Support/Colab Radar/`. Live and simulation databases are separate. They may contain local task IDs, GPU preferences, timestamps, opaque authorization bindings, request IDs, operation names and exact runtime names. Treat these files as private.
- Notifications contain minimal task information. A successful request to the notification service does not confirm that someone saw it. Check lock-screen notification settings as appropriate.
- The official Colab CLI manages its own credentials. Radar runs its `sessions` command with an isolated temporary session file, closed input and a timeout. It stores the resolved CLI path and explicit backend preference for a watch. Install the CLI from a trusted source and keep the account unchanged while watching.
- The optional agent bridge runs a helper with the Python interpreter of the pinned CLI. It checks the default CLI session file for conflicts without editing it. Proxy credentials stay in the helper process. The private task record retains Jupyter kernel and session IDs until detach. A hash of the calling thread ID, when available, helps prevent accidental cross-thread use. This does not isolate processes with the same OS account. Other machines and custom CLI configs are outside its view.
- Attaching runs a hardware probe and can start a separate kernel on the same VM. A script can access the files and credentials available to that kernel. Only run trusted scripts and transfer authorized files. Local text logs can contain sensitive program output. Treat them as private. Closing the app or detaching a link does not stop billing.
- External assignments are represented by a truncated SHA-256 reference. This stable key is linkable across checks. Only `handoff` displays the actual external identifier. `confirm` reads it on standard input and saves the client-reported memory and time. Neither record is proof of ownership or ongoing training.
- Ordinary Radar views omit credentials, proxy URLs and raw responses. Keep handoff output private. The training client must authenticate independently.
- `connect` and `open` pass the verified endpoint to the default browser in a Colab notebook URL. This identifier may enter browser history, browser sync and screenshots. No OAuth credential or proxy token is included. Confirm the signed-in account before starting work.
- `--return-to caller` waits for local task state. The host agent can see that tool's output. Optional Codex and Claude cloud push routes store a session identifier and local transport path in the private database until the notice is reserved. Deleting a record is not secure erasure. A push shares a local task ID, outcome, model and, where applicable, a deadline with that agent. Use only a trusted session and local client. A pushed input may start a model turn. Never treat it as permission to spend, claim or execute.
- The Mac app runs code from its local source checkout. Build from a trusted copy. The optional skill linker points the selected agents at that same checkout. Review updates before running them. An offline preview uses a temporary home and never opens a real session.
- Agent installation creates a per-user launchd entry under `~/Library/LaunchAgents/` with local paths. A trusted interpreter and a trusted source tree are required. Keep credentials, launchd files and real logs out of Git.
- To stop, first check all live resources, then follow [recovery and removal](docs/google.md#recovery). Removing local files does not release an instance. Keep unresolved state until you have checked the original account.

## Safety limits

Discovery and watch cannot allocate or delete a runtime. For Radar allocations, claim before connecting. Deletion of a Colab runtime is irreversible. A client connecting between the final activity check and deletion may not be visible. Disconnected machines cannot enforce a server-side timer. Do not use the alpha for work that cannot tolerate losing an unclaimed runtime.

Report suspected security issues privately to the maintainer, using a private vulnerability report if enabled. Include a minimal offline example and version information. Do not publicly post credentials, local paths, screenshots, API responses, database files or actual runtime identifiers. Revoke compromised credentials with the provider.
