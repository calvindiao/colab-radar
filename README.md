<img align="right" src="docs/assets/radar.svg" width="64" height="64" alt="">

# Colab Radar

**Open an assigned Google Colab GPU or TPU from your Mac.** Waiting for an A100? Let Radar check your account in the background and send a Mac notification when Colab assigns it. Claude Code and Codex can receive the result in the same local conversation.

[**Download v0.3 alpha · Source ZIP**](https://github.com/calvindiao/colab-radar/archive/refs/tags/v0.3.0-alpha.2.zip) · [Release notes](https://github.com/calvindiao/colab-radar/releases/tag/v0.3.0-alpha.2) · [简体中文](docs/zh-CN.md) · [Google setup](docs/google.md) · [Agent guide](docs/agents.md) · [MIT License](LICENSE)

<img src="docs/assets/mac.png" alt="Colab Radar on macOS with Connect selected and an A100 GPU as the target" width="510">

## Already have a GPU in your browser?

**Local development preview.** This feature requires the current checkout. The linked v0.3 Alpha 2 archive has the earlier workflow. Use [Google Colab CLI 0.8.1](https://pypi.org/project/google-colab-cli/0.8.1/) with the same Google account and run `./scripts/install-skill.sh both`. Open a fresh local Claude Code or Codex session.

Choose **Agent → Find my GPU** and paste the handoff prompt into one chat. Radar checks the actual model and memory on the assigned VM. You can then authorize individual scripts and file transfers. End the runtime in Colab when finished. [Setup, commands and recovery](docs/agents.md#use-a-browser-gpu).

## Try it offline

The preview needs no Google sign-in and uses no compute units. Choose either the Mac window or the terminal.

**Mac window** · macOS 13+, Swift toolchain and Python 3.9+

1. [Download the source ZIP](https://github.com/calvindiao/colab-radar/archive/refs/tags/v0.3.0-alpha.2.zip) and unzip it.
2. Double-click **Colab Radar.command** in Finder. The first launch builds the app locally.
3. Choose **Try offline**. Switch between GPU and TPU, simulate an assignment, or skip ahead to see what happens if nobody claims it.

Keep `dist/Colab Radar.app` in the project folder. The app uses the Python environment in that folder when available. To rebuild after moving the folder, run `./scripts/build-mac.sh`.

**Terminal** · Python 3.9+ with the standard library

```sh
git clone --depth 1 --branch v0.3.0-alpha.2 https://github.com/calvindiao/colab-radar.git
cd colab-radar
./colab-radar demo
```

If you already downloaded the ZIP, run just `./colab-radar demo` inside the extracted folder. Use `./colab-radar menu` for an interactive walkthrough.

## Choose a workflow

| Mode | Use it when | What happens |
| --- | --- | --- |
| **Connect** | Colab already assigned a device | Checks your assignments and opens a blank notebook on a verified endpoint. No new runtime request. |
| **Agent** | A browser GPU is ready | Prepare a local handoff. Verification and work require separate authorization. |
| **Watch** | A browser or another client is requesting a device | Checks every 5 minutes and notifies you on a match. The original client remains responsible for the runtime. |
| **Request** | You want Radar to request a device | Requires management access, a healthy Mac worker and confirmation for this task. A ready runtime has a 10-minute claim window. |

For **Connect** and **Watch**, use a signed-in [Google Colab CLI](https://github.com/googlecolab/google-colab-cli) by default. Run `colab sessions` once in a private terminal. Alternatively, choose **Radar API** in Settings after [configuring Google access](docs/google.md#read-only-first). These logins can use different accounts.

> [!IMPORTANT]
> **A successful allocation may start consuming compute units immediately.** Eligibility tells you what you can request. Discovery shows your assignments. Radar cannot see Google's unassigned capacity.

## Use the CLI

```sh
./colab-radar discover --gpu A100
./colab-radar connect --gpu A100
./colab-radar connect --tpu V5E1
```

Pick the command for your device. The default is A100. Use `--gpu A100,L4` or `--tpu V5E1,V6E1` for an ordered choice. If more than one assignment matches, select a specific `--ref` from `discover`. Check the account and hardware in the notebook before starting a render, training job or other work. [Opening a page](docs/google.md#handoff) does not confirm a connection.

For background checks, [enable the worker](docs/google.md#watch-existing-assignments) once. The CLI watch defaults to 5 hours. The Mac window lets you choose the duration. Closing the terminal or window does not cancel a task. A sleeping Mac can miss checks. An idle worker makes no requests to Google.

```sh
./colab-radar watch --gpu A100 --max-minutes 60
./colab-radar status
```

### Claude Code and Codex

Install the optional [agent skill](skills/colab-radar/SKILL.md) with `./scripts/install-skill.sh both`, or replace `both` with `claude` or `codex`. A local agent can run a normal shell command and receive its result in the same conversation. No MCP server is required.

```sh
./colab-radar watch --tpu V6E1 --max-minutes 60 --return-to caller --json
```

If the tool call ends early, retrieve the task ID with `status --json` and reconnect with `receive TASK_ID --timeout 300 --json`. The [agent guide](docs/agents.md) covers optional detached notifications and connection reports.

## If Radar requests a runtime

Review the [supervised live workflow](docs/google.md#supervised-live-test-only) first. A local preview is safe to run with `./colab-radar plan --gpu A100`. Radar requests standard configurations only, one at a time, at most 12 attempts in 2 hours, at least 10 minutes apart. Rate limits extend the delay. After an ambiguous response Radar checks the original request.

- **Found** means an existing assignment. Open it with `./colab-radar open TASK_ID`. Radar cannot claim or delete it.
- **Ready** means Radar created the runtime. Use **Claim & open** or run `./colab-radar claim TASK_ID` before the deadline, then `./colab-radar open TASK_ID`. Claiming ends automatic cleanup even if you cannot connect. End the runtime yourself when finished.
- **Unclaimed after 10 minutes** triggers ownership and activity checks. Radar only attempts to release a verified idle runtime it created. A sleeping or offline Mac cannot enforce a server-side deadline. For **protected** or **review**, [check Colab manually](docs/google.md#recovery). Charges may continue.

## Project status

This alpha ships as source code. We tested the Mac window in offline mode. Automated tests cover handoff and cleanup with simulated runtimes. We have checked CLI discovery, Google sign-in, Keychain reuse, GPU and TPU eligibility, and Mac notification submission on macOS. A complete live allocation, same-runtime browser attachment and cleanup still need supervised testing. The new agent bridge has been tested offline with simulated services. Only explicit commands transfer files or run scripts.

[Contributing and tests](CONTRIBUTING.md) · [Security](SECURITY.md) · [Google Colab FAQ](https://research.google.com/colaboratory/faq.html)

Colab Radar is an independent project and is not affiliated with Google.
