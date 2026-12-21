# Using Colab Radar from a local agent

Give **one process** responsibility for requesting a runtime. A person or an authorized training client can follow the same task by ID. Radar's macOS worker manages the clock. A model only needs to act when the task changes state.

[Quick start](../README.md) · [Google setup](google.md) · [Recovery](google.md#recovery) · [Privacy](../SECURITY.md)

## Use a browser GPU

The experimental GPU bridge in v0.4 Alpha 1 uses internal interfaces in Google Colab CLI 0.8.1. Live end-to-end verification is pending. Both clients use the same skill. A remote-only agent needs an approved way to execute on the Mac. No SSH server or extra Radar OAuth grant is required.

1. Install [Google's CLI 0.8.1](https://pypi.org/project/google-colab-cli/0.8.1/) in its own environment with `uv tool install google-colab-cli==0.8.1` if needed. Check the account with `colab sessions` in a private terminal. Use the same Google account in the browser. Leave any existing training client alone.
2. Run `./scripts/install-skill.sh both` in this checkout. Start a new **local** Claude Code or Codex session.
3. Connect a notebook to your GPU on the Colab website. In the Mac app choose **Agent → Find my GPU**. Verify the assignment, copy the prompt and paste it into **one** local chat. Alternatively, ask that agent to check your newly assigned GPU and report its memory. The agent can use the two commands below.

```sh
./colab-radar watch --once --source cli --gpu A100 --json
# Use the task_id from the found result. Skip the watch if the app provided one.
./colab-radar attach TASK_ID --yes --json
```

The Mac copy button runs `attach TASK_ID --check --json` first. This checks the pinned CLI version locally. It does not sign in, connect to the VM or run the hardware probe. Only `attach TASK_ID --yes` can establish the real link.

Only authorize a runtime you own and recognize. If multiple assignments exist, use `discover` and repeat the one-shot watch with `--ref REF` for the selected device. If you cannot distinguish them, stop. A local CLI alias for the same endpoint also blocks attachment. Other machines and custom session files cannot be detected.

Attachment checks the precise assignment, model, variant and memory shape. It runs a fixed `nvidia-smi` probe on that VM. The result must be `connected` with `agent_attached=true`. `client_memory_mib` reports the GPU memory at verification time. A kernel may be started on the existing machine. Files are shared on the VM, but Python variables in the browser may be absent.

### Work on the same GPU

Use `--yes` only for an authorized operation. These examples assume a local Python script that reads the input and writes a checkpoint under `/content`. No file is implicitly uploaded. Radar sends the script as a Python cell. It does not run a local Python file on your Mac.

```sh
./colab-radar upload TASK_ID ./samples.jsonl /content/samples.jsonl --yes --json
./colab-radar exec TASK_ID --file ./train.py --timeout 3600 --output ./training.log --yes --json
./colab-radar download TASK_ID /content/checkpoint.zip ./checkpoint.zip --yes --json
./colab-radar detach TASK_ID --json
```

Use new filenames. The remote upload check is not atomic with other clients. Downloads and optional text logs use private local files. Keep logs private and avoid printing secrets. Use small transfers or split large artifacts into chunks. The CLI file client buffers data in memory. Checkpoint early and verify downloads before ending your runtime.

**Recovery.** Use `status TASK_ID --json` to read `agent_operation` and `agent_result`. A completed script means its cell returned, not that a background training process finished. An interrupted operation may still be running even if the local record says `pending` or `unknown`. Check the notebook, logs and saved outputs before trying again. Every operation checks for the original assignment. A missing or changed assignment never triggers an allocation. A link blocks additional Radar jobs. If a link outlives the VM, detach locally. Detaching does not terminate a kernel, VM or billing. Stop the runtime in Colab when done.

To rehearse without an account, add `--simulate` to the one-shot watch, attach and detach commands. The simulated device is synthetic. Script execution and file transfers are disabled in simulation.

## Get the result in the requesting thread

The [Colab Radar skill](../skills/colab-radar/SKILL.md) runs the CLI from a trusted checkout. Optionally run `./scripts/install-skill.sh codex`, `./scripts/install-skill.sh claude` or `./scripts/install-skill.sh both`. This links the skill into `~/.agents/skills/colab-radar` or `~/.claude/skills/colab-radar` without overwriting another skill. Open a fresh session. To uninstall, remove only the links you installed. See [Codex skills](https://developers.openai.com/codex/skills/) and [Claude Code skills](https://code.claude.com/docs/en/skills).

**Direct return** is the simple option for both clients. Have the initiating agent run this from the checkout, on the computer where Radar is installed.

```sh
./colab-radar watch --gpu A100 --max-minutes 60 --return-to caller --json
```

The Mac worker checks account assignments. The original shell command watches its own local task ID, returning one JSON result when the job changes to a state that requires attention. Keep the command attached to the originating tool session, or use the client’s background shell facility. If a shell timeout is likely, start the watch without `--return-to` and use `./colab-radar receive TASK_ID --timeout 300 --json` in that thread. A timeout returns `receive_timed_out: true`. Neither a timeout nor closing a listener cancels the task. Reconnect with the same ID. Do not issue another request.

A cloud-only checkout cannot read the Mac database. If it has no approved local execution path, use an explicitly bound notification or have a person handle the Mac notification. Never copy Google credentials to a thread. A local tool can open an existing assignment with `./colab-radar connect --tpu V5E1` or use `open TASK_ID` for a previously verified job. Check hardware inside the notebook before reporting success.

### Optional detached notices

Only use a push route when the user wants that destination notified. A notice can wake a model, use its quota and appear as an input in that conversation. A direct return does not send a new chat message. Check the selected route on the Mac before starting. The checks below never post messages.

| Destination | Check | Requirements |
| --- | --- | --- |
| Codex | `./colab-radar return-check codex` | Install the optional `.[codex]` extra in the Radar environment. The originating process supplies `CODEX_THREAD_ID`. A compatible [Codex app server](https://developers.openai.com/codex/app-server/) must already expose its private local Unix socket and know that thread. |
| Claude Code cloud | `./colab-radar return-check claude-cloud` | Install and sign in to the [Claude CLI](https://code.claude.com/docs/en/claude-code-on-the-web) on the Mac. Supply the exact authorized cloud session in `COLAB_RADAR_CLAUDE_SESSION_ID` or a compatible cloud `CLAUDE_CODE_SESSION_ID`. The check verifies local authentication, not cloud delivery. A local session UUID is insufficient. |

If unavailable, use `caller`. Replace `--return-to caller` with `--return-to codex` or `--return-to claude-cloud` only after a successful check. These routes also work with a separately approved live wait. No agent daemon is started, and no destination is inferred from recent chats.

If the Mac wakes after the claim window closes, Radar skips the expired claim offer. A pending notice can then report the cleanup result, including a runtime that needs attention. The worker reserves at most one submission before contacting the agent. A failed or uncertain submission is not replayed. Check `return_status` in the task snapshot. `available` is a local result. `submitted` means the transport accepted a request, not that anyone read it. `unconfirmed` means the outcome is unknown. `stale` means that an obsolete result was skipped. The original Mac alert and claim deadline stay independent. A notice never claims, executes code or releases an instance.

## Choose one requester

| Who requests the GPU? | Start | When the GPU appears | Who ends it? |
| --- | --- | --- | --- |
| Browser or another training client | [`watch`](google.md#watch-existing-assignments) | `watching → found → connected` | The original client |
| Radar with explicit consent | [`wait --live`](google.md#supervised-live-test-only) | `waiting → creating → ready → claimed → connected` | Radar checks unclaimed instances. After a claim, the client is responsible. |

A live wait that finds an existing matching GPU takes the `found` path immediately. Never issue `claim`, `release` or `resolve` for an external runtime. A task ending with `existing_runtime` found another assignment and stopped without creating one.

## Rehearse a read-only watch

Use a shell in the project directory. If you have an unfinished simulation, inspect it with `./colab-radar status --simulate` first. Use `./colab-radar reset-demo --simulate` to close it when finished. Simulation uses a separate database and clock, and never opens Keychain.

```sh
./colab-radar watch --gpu A100 --simulate --scenario appears --json
./colab-radar advance 300 --simulate --json
```

Copy the local `task_id` into `TASK_ID` below. The second check finds the simulated GPU. Only the explicit handoff returns its full identifier. The sample report contains synthetic data.

```sh
./colab-radar handoff TASK_ID --simulate --json
printf '%s\n' '{"runtime_name":"demo-a100","gpu":"A100","memory_mib":40960}' |
  ./colab-radar confirm TASK_ID --simulate --json
./colab-radar events --task TASK_ID --simulate --json
```

Expect one `connection_reported` event, `state=connected`, `external=true` and zero allocation attempts. To exercise a collision, use `--scenario multiple` with both `discover` and `watch`. Select one result with `--ref REF`.

## Rehearse a Radar allocation

```sh
./colab-radar plan --gpu A100 --json
./colab-radar wait --simulate --gpu A100 --scenario pending --json
./colab-radar advance 60 --simulate --json
./colab-radar status --simulate --json
```

Expect `creating` followed by `ready` with `claimable: true`. Replace `TASK_ID` with the local `task_id` from the wait. Keep the simulation flag on every command.

```sh
./colab-radar claim TASK_ID --simulate --json
./colab-radar handoff TASK_ID --simulate --json
./colab-radar events --task TASK_ID --simulate --json
```

The claim stops automatic cleanup. Handoff checks the resource and returns its simulated `runtime_name`. Neither command opens a notebook, executes a workload, or proves a connection.

### Exercise a missed notification

If both A100 and L4 are acceptable, try a simulated capacity refusal followed by a successful allocation.

```sh
./colab-radar wait --simulate --gpu A100,L4 --scenario fallback --json
./colab-radar advance 600 --simulate --json
./colab-radar advance 600 --simulate --json
./colab-radar events --simulate --json
```

The first advance makes L4 ready. The second lets the claim window expire and verifies release. Try `--scenario in-use` to see activity block deletion, or `--scenario lost-create` to see why a missing response requires review.

## Coordinate one live request

First read the [supervised test requirements](google.md#supervised-live-test-only). Confirm that a client can use an existing runtime and that a person can end it manually. Do not run a second allocation loop in another agent, terminal, or browser.

| Stage | Requester | Training client |
| --- | --- | --- |
| Before waiting | Confirm allowed GPUs, duration, and attempt count with the user. Preview with `plan`. | Prepare the workload without requesting a GPU. |
| `waiting` or `creating` | Watch the original task. After a timeout, let Radar check that request. | Wait for a ready event. Do not start another runtime. |
| `ready` | Notify the intended recipient with the GPU, local task ID, and deadline. | Recheck `claimable`. Claim only with permission, before connecting. |
| `claimed` or `found` | Stop requesting. Keep the task ID for the connection report. | Run `handoff`, connect to that exact resource, verify the hardware, then send the report to `confirm`. |
| Work finished or connection failed | Keep further allocations stopped. | Check the original runtime and end it in your client when safe. |

Only an explicit authorization for this wait permits an agent to use `wait --live --yes`. Sign-in, eligibility, and previous runs do not authorize spending compute units or claiming a runtime. Radar can return a bounded notice to the chosen thread. Only a separate authorized action may claim the device.

## Report a connection

Run `./colab-radar handoff TASK_ID --json` locally. Treat the result as private. The `runtime_name` field is a CLI endpoint for `source=cli`, or a full resource name for `source=api`. A CLI endpoint is not a local `colab -s` alias. If the client cannot identify the same runtime, stop and inspect it manually. Never rewrite session files or pass proxy credentials between agents.

After connecting, check the hardware **inside the connected GPU runtime**. An A100 label alone does not establish GPU memory capacity.

```sh
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits
```

Have the authorized local client send a single JSON line to `./colab-radar confirm TASK_ID --json` on standard input. Keep real identifiers out of command arguments, chat and public logs.

| Required field | Value |
| --- | --- |
| `runtime_name` | Exact identifier of the runtime the client actually reached, in the same format as the handoff |
| `gpu` | Model code observed by the client, such as `A100` |
| `memory_mib` | Positive integer from the connected GPU, in MiB |

Radar checks the current assignment again and rejects a missing or changed runtime or a conflicting report. A repeated identical report for the same active runtime has no additional effect. The event records a client assertion. It cannot prove that training started or is still running. Check `connection_reported_at` and `client_memory_mib` on the local snapshot.

On the first accepted report Radar saves `connection_reported`, then submits a Mac notification. If that fails, the connection record remains. Check `connection_notification_submitted` separately from `notification_submitted`, which describes the initial GPU alert. Simulation records both outcomes without displaying notifications.

For a TPU, report only the exact runtime name and observed TPU code. A simulated example is `{"runtime_name":"demo-v5e1","tpu":"V5E1"}`. Do not invent a GPU memory value. Task and event JSON includes `variant`, `accelerator` and the appropriate GPU or TPU field.

## Consume events reliably

- `status TASK_ID --json` reads a local snapshot. `events --task TASK_ID --follow --json` streams one JSON object per line. Use `--after N` to resume after the last processed `seq`. A non-streaming read returns up to 500 events and a cursor. Prefix these commands with `./colab-radar`.
- Check `schema_version` (currently `1`), `mode`, `task_id`, `state`, `error_code`, and `claimable`. Timestamps include a UTC offset. Recheck current state before acting on a replayed event. Notification submission cannot confirm that anyone saw it.
- Use `kind` for the original command and `external` for ownership. A `wait` may end in `found`. A watch counts reads in `scans`, never in `attempts`. A short `ref` identifies a result within the same source. Do not use it to infer that another account or data source sees the same assignment.
- `cancel` stops future requests. `release` declines an unclaimed runtime. Only `released` confirms absence. For `protected` or `review`, [check the account manually](google.md#recovery).
- Exit codes describe command execution. **0** means handled, **1** an immediate stop or exhausted wait, **2** an error, and **130** interruption. Check the returned state even on success.

Keep runtime names, credentials, proxy responses, and notebook paths local. Use synthetic examples in public issues. Local programs running as the same user share a trust boundary.
