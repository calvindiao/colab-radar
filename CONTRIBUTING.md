# Contributing

Start with the offline workflow. No Cloud project, GPU allocation, local Google login or LaunchAgent installation is needed for the tests.

```sh
python3 -B -m unittest discover -v
./colab-radar demo
./colab-radar discover --simulate --scenario multiple --json
./colab-radar plan --gpu A100,L4 --json
```

The OAuth flow test uses the optional Google dependencies and a mocked browser callback. It is skipped in a standard-library-only environment. For the complete suite, use a virtual environment with `.[google]` installed. Lint and format with `ruff check .` and `ruff format --check .`.

## Code map

| File in `colab_radar/` | Responsibility |
| --- | --- |
| `domain.py`, `store.py` | Typed state, account and allocation values, per-mode SQLite, event history and writer lock |
| `engine.py` | Allocation intent, recovery, handoff, claim deadlines, guarded cleanup |
| `observe.py` | Bounded assignment checks, external references and client connection reports |
| `colab_cli.py` | Isolated reads from the official CLI with a strict output parser |
| `attach.py`, `_web_client.py` | Local browser GPU links and isolated, version-specific CLI operations |
| `sim.py` | Offline provider with a persistent virtual clock and synthetic outcomes |
| `auth.py`, `google.py` | Optional desktop OAuth, Keychain and the public REST adapter |
| `macos.py` | Notifications and per-user launchd registration |
| `notebook.py` | Single-read connect and verified Colab browser links |
| `relay.py` | Task-specific local waits and opt-in, one-shot agent notices |
| `cli.py`, `display.py`, `menu.py` | Commands, stable JSON views and interactive launcher |

The native SwiftUI client in `mac/` consumes the same public JSON as a local agent. On macOS, run `./scripts/build-mac.sh` then `open "dist/Colab Radar.app" --args --preview` for a simulation-only window. Try Connect, Watch and Request with both device types. Exercise an explicit claim and a skipped 10-minute window. The demo must never start a browser, install a worker or change a Google login. Only commit source and synthetic UI images, never the built app.

Preserve one active task per mode, one remote writer and the claim barrier. Never turn an uncertain response into another creation. A read-only operation cannot create or delete a runtime. Tests should use synthetic inputs and a controlled clock. Include a regression test for any change to retry, cleanup, credential handling or output redaction.

Use the [offline handoff exercises](docs/agents.md) to test both ownership paths. The CLI adapter tests use a synthetic executable and need no installed Colab CLI. When its format changes, add redacted fixtures for valid output, unexpected diagnostics and an empty account. Reject unknown output rather than treating it as an empty list.

Before sharing, inspect the exact files to be published. Exclude personal records, downloaded client configuration, local notes, runtime artifacts and shell output containing identifiers. Use clean-room examples. Check source licenses before incorporating code.

Before a public live release, demonstrate a same-runtime connection from both a human client and an authorized agent, an unclaimed idle release, active-session protection, workers resuming after sleep, notification behavior and recovery after a lost response. Record observed behavior separately from offline tests. Check OAuth verification requirements before publishing. Include the [MIT License](LICENSE) with distributions.
