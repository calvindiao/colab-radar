# Colab Radar

Wait for a GPU on Google Colab, get a Mac notification, then claim the runtime or let the worker check it for release. The default target is **A100**. This independent project is not affiliated with Google.

[中文快速上手](docs/zh-CN.md) · [Google setup and recovery](docs/google.md) · [Agent interface](docs/agents.md) · [Privacy](SECURITY.md)

**Local alpha.** The offline walkthrough, CLI and mocked API workflow are testable today. Google sign-in, allocation, same-runtime handoff and automatic release still need a controlled live test. The experimental live path requires separate setup and explicit consent. Do not rely on it for unattended billing control.

## Try it offline

On macOS, open **Colab Radar.command** in Finder. The Terminal menu starts in simulation mode. Press **L** for English. Alternatively, from the checkout with Python 3.9 or newer, run

```sh
./colab-radar demo
./colab-radar plan --gpu A100,L4
```

The demo uses a temporary database. No account, network connection, API key, background service or AI client is needed. The plan is a local preview.

For a hands-on walkthrough, simulate a capacity refusal for A100 and explicitly allow L4.

```sh
./colab-radar wait --simulate --gpu A100,L4 --scenario fallback
./colab-radar advance 600 --simulate
./colab-radar status --simulate --json
```

The second attempt should be ready on L4. Copy the local task ID from the output. To keep it, run `./colab-radar claim TASK_ID --simulate`. To exercise cleanup instead, advance another 600 seconds.

```sh
./colab-radar advance 600 --simulate
./colab-radar events --simulate
```

The simulation clock moves only when advanced. Closing a terminal does not advance it. Use `./colab-radar reset-demo --simulate` to close an unfinished simulation. Try `--scenario in-use`, `unknown`, `pending`, `lost-create` or `lost-delete`. No simulation opens the Google credential store or uses real compute.

## Before using Google

The [public Colab API](https://developers.google.com/colab/api/reference/rest) reports account eligibility, with no public live inventory check. Waiting for a GPU requires a **real allocation request**. Compute units may be consumed as soon as a runtime is assigned, even if the notification is missed.

1. Follow [Google setup](docs/google.md) to install the optional dependencies and sign in with a desktop OAuth client. Start with read-only access and `./colab-radar account`.
2. Confirm that you have a client able to attach to an existing runtime by name. Opening a notebook in a browser is not a verified way to attach. **Do not start a live wait without a handoff and manual cleanup plan.**
3. Only for a supervised test, grant management access, check notifications, install the user LaunchAgent and verify its heartbeat. With no task the worker does not contact Google.
4. Preview the settings. A live wait requires `wait --live` and a separate confirmation. The terminal can close after the worker has been armed. Keep the Mac awake and online.
5. **Claim before connecting.** A claim stops automated cleanup. It does not attach a notebook. `handoff TASK_ID` checks the original resource and prints its name without credentials. End claimed runtimes in your own client.

## Behavior and limits

- One open task per mode and per local user. A new wait stops if an existing runtime is detected. No cross-device lock.
- Standard GPU shapes only. Targets are tried in the order requested, one per attempt. Standard and high-memory eligibility are shown separately. Never infer GPU memory from host memory.
- Up to 12 logical attempts in two hours, at least 10 minutes apart. Options can reduce this budget. Only explicit capacity signals advance the list. Rate limits back off and ambiguous responses stop further creation. These settings do not guarantee availability or account standing. See the [Colab FAQ](https://research.google.com/colaboratory/faq.html) and [Google API terms](https://developers.google.com/terms).
- A separate **10-minute claim window** starts when allocation is confirmed. Expiry closes the claim window. A worker normally checks once per minute. Actual release can be later due to sleep, logout, connectivity, permissions or service delays.
- Before deleting, the worker checks original ownership, the current account binding, the exact resource and spec, and visible Jupyter activity. Activity blocks deletion. Uncertainty triggers bounded rechecks and then manual review. **Unverified resources may continue to bill.** Deletion is irreversible. An empty session list cannot exclude all external use.
- No keepalive, training execution, account rotation or automatic re-acquisition after release. JSON output and events work with local coding agents. A separate MCP server is unnecessary.

Run `./colab-radar --help` for the complete CLI. Type `./colab-radar menu` for the interactive launcher. For local tests and release criteria, see [Contributing](CONTRIBUTING.md).
