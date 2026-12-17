<img align="right" src="docs/assets/radar.svg" width="64" height="64" alt="">

# Colab Radar

**Get a Mac notification when your Google Colab account has a matching GPU.** Find an existing runtime, pass it to a training client, and record the connection. You can also ask Radar to request a GPU with a time limit.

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

## Already using the Colab CLI?

With Google's [Colab CLI](https://github.com/googlecolab/google-colab-cli) signed in, check your current assignments from the checkout. No separate Radar login or background service is needed for this command.

```sh
./colab-radar discover --gpu A100
```

Use [read-only watch](docs/google.md#watch-existing-assignments) when another client is requesting the GPU. The default checks every **5 minutes** for up to **5 hours**. On a match, Radar stops checking and submits a notification. Only the original client manages that runtime.

## Choose a mode

| Goal | Where to start | Result |
| --- | --- | --- |
| Look for an assigned GPU | `./colab-radar discover` | One read with model, host memory configuration and a private reference |
| Notify on a match now | `./colab-radar watch --once` | A local handoff task if a GPU matches, with no allocation or cleanup |
| Watch another client's assignment | `./colab-radar watch --gpu A100` | A bounded read-only watch with the [Mac worker](docs/google.md#watch-existing-assignments) |
| Preview a wait | `./colab-radar plan --gpu A100` | Local request limits |
| Practice a handoff | `./colab-radar wait --simulate` | An offline task you can claim or let expire |
| Check your account | `./colab-radar account` after [read-only sign-in](docs/google.md#read-only-first) | Colab subscription and GPU eligibility |
| Request a GPU | [Supervised live test](docs/google.md#supervised-live-test-only) | A real request with separate management permission and explicit confirmation |

> [!IMPORTANT]
> **A live request can spend compute units as soon as Colab assigns a runtime.** `account` reports [eligibility](https://developers.google.com/colab/api/reference/rest/v1beta/runtimespecs/list). `discover` and `watch` show assignments already visible to your account. None of these commands reports free capacity in Google's fleet.

## When Radar requests the GPU

- **Choose the GPU.** The default is A100 only. Use `--gpu A100,L4` if either works. A capacity refusal advances to the next model. Rate limiting delays a retry of the same model. Radar requests standard configurations only.
- **Set a limit.** Radar allows up to 12 attempts in 2 hours, at least 10 minutes apart. Rate limits extend the delay. After an ambiguous allocation response, Radar checks the original request and stops new allocations.
- **Use one requester.** Before each request Radar checks for existing runtimes. A match produces `found`. Any other active runtime blocks creation. Coordinate other clients separately. The Mac worker makes no Google requests while idle.

### When the notification arrives

For **`found`**, go directly to step 2. An existing runtime has no claim deadline and Radar cannot release it.

1. **For `ready`, claim within 10 minutes.** Run `./colab-radar claim TASK_ID` before the deadline. This cancels automatic cleanup.
2. **Connect to the same runtime.** Run `./colab-radar handoff TASK_ID` to verify its identity and get its name. Connect in your own client. Radar does not open a notebook or start training.
3. **Report the connection.** The [training client](docs/agents.md#report-a-connection) can send the runtime identifier, GPU and observed memory to `confirm`. Radar records `connected` and sends a second Mac notification.
4. **End the runtime** in your client when you finish. If you cannot connect, [check Colab directly](docs/google.md#recovery) to avoid leaving a billable runtime open.

Only an unclaimed runtime created by Radar is eligible for automatic cleanup. Radar checks ownership and looks for Jupyter sessions and kernels before deleting. Visible activity blocks deletion. For `protected` or `review`, [check Colab manually](docs/google.md#recovery). A sleeping or offline Mac cannot enforce the deadline. **Charges may continue.**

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

On macOS we tested discovery with Google Colab CLI 0.8.1, read-only Google sign-in, Keychain reuse, eligibility checks and notification submission. The connection report and automatic cleanup have offline test coverage. A complete live run from Radar allocation through attachment and cleanup still needs supervised testing.

[Contributing and tests](CONTRIBUTING.md) · [Security](SECURITY.md) · [Colab usage limits](https://research.google.com/colaboratory/faq.html) · [Google API terms](https://developers.google.com/terms)

Colab Radar is an independent project with no affiliation with Google.
