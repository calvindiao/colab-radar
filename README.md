<img align="right" src="docs/assets/radar.svg" width="64" height="64" alt="">

# Colab Radar

**Wait for a Google Colab GPU from your Mac.** Choose a GPU and set a time limit. Radar sends a macOS notification when Colab assigns a runtime. You have up to **10 minutes** to claim it.

[![Offline checks](https://github.com/calvindiao/colab-radar/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/calvindiao/colab-radar/actions/workflows/tests.yml)
&nbsp; macOS · Python 3.9+ · Alpha

[简体中文](docs/zh-CN.md) · [Google setup](docs/google.md) · [Agent guide](docs/agents.md) · [Recovery](docs/google.md#recovery) · [Privacy](SECURITY.md)

## Try it offline

The demo uses Python's standard library and a temporary database. Once cloned, it needs no network, Google account, or GPU.

```sh
git clone https://github.com/calvindiao/colab-radar.git
cd colab-radar
./colab-radar demo
```

The last three states show how each simulated wait ends.

```text
Claim before deadline     creating → ready → claimed
Unclaimed after 10 min    checking → deleting → released
Existing activity         ready → checking → protected
A100 full, L4 accepted    creating → ready → claimed
```

Prefer a menu? Open **Colab Radar.command** in Finder. Press **L** for English, then **1** for the demo.

After [Google setup](docs/google.md#read-only-first), double-click **Sign in with Google.command** or press **S** in the menu for read-only sign-in and eligibility.

## Choose a mode

| Goal | Where to start | Result |
| --- | --- | --- |
| Preview a wait | `./colab-radar plan --gpu A100` | Local request limits |
| Practice a handoff | `./colab-radar wait --simulate` | An offline task you can claim or let expire |
| Check your account | `./colab-radar account` after [read-only sign-in](docs/google.md#read-only-first) | Colab subscription and GPU eligibility |
| Request a GPU | [Supervised live test](docs/google.md#supervised-live-test-only) | A real request with separate management permission and explicit confirmation |

> [!IMPORTANT]
> **A live wait can spend compute units as soon as Colab assigns a runtime.** Google's [runtime specs API](https://developers.google.com/colab/api/reference/rest/v1beta/runtimespecs/list) reports eligibility. It cannot tell you whether a GPU is free right now.

## How a live wait works

- **Choose the GPU.** The default is A100 only. Use `--gpu A100,L4` if either works. Radar rotates through your list one attempt at a time, including after a rate limit. It requests standard configurations only.
- **Set a limit.** Radar allows up to 12 attempts in 2 hours, at least 10 minutes apart. Rate limits extend the delay. After an ambiguous allocation response, Radar checks the original request and stops new allocations.
- **Use one requester.** Radar stops if it detects an existing runtime. Coordinate other clients separately. The macOS worker makes no Google requests while idle.

### When the notification arrives

1. **Claim before connecting.** Run `./colab-radar claim TASK_ID` before the deadline. This cancels automatic cleanup.
2. **Connect to the same runtime.** Run `./colab-radar handoff TASK_ID` to verify its identity and get its name. Connect in your own client. Radar does not open a notebook or start training.
3. **End the runtime** in your client when you finish. If you cannot connect, [check Colab directly](docs/google.md#recovery) to avoid leaving a billable runtime open.

If nobody claims it, Radar checks ownership and looks for Jupyter sessions and kernels before deleting. Visible activity blocks deletion. For `protected` or `review`, [check Colab manually](docs/google.md#recovery). A sleeping or offline Mac cannot enforce the deadline. **Charges may continue.**

## For scripts and coding agents

Read local state and follow events without polling Google. To practice the full timeout path, run the following in a fresh simulation.

```sh
./colab-radar wait --simulate --gpu A100
./colab-radar status --simulate --json
./colab-radar advance 600 --simulate
./colab-radar events --simulate --json
```

The simulated clock advances by 10 minutes. Look for `released` in the event history. The [agent guide](docs/agents.md) covers event streaming, handoff, and failure recovery. Radar runs without an AI model or MCP server.

## Project status

We tested read-only Google sign-in, Keychain reuse, GPU eligibility checks, and notification submission on macOS. Radar's live allocation, connection to the same runtime, and automatic release still need an end-to-end test. Keep live tests supervised.

[Contributing and tests](CONTRIBUTING.md) · [Security](SECURITY.md) · [Colab usage limits](https://research.google.com/colaboratory/faq.html) · [Google API terms](https://developers.google.com/terms)

Colab Radar is an independent project with no affiliation with Google.
