# Using Colab Radar from a local agent

Give **one process** responsibility for requesting a runtime. A person or an authorized training client can follow the same task by ID. Radar's macOS worker manages the clock. A model only needs to act when the task changes state.

[Quick start](../README.md) · [Google setup](google.md) · [Recovery](google.md#recovery) · [Privacy](../SECURITY.md)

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
printf '%s\n' '{"runtime_name":"runtimes/demo-a100","gpu":"A100","memory_mib":40960}' |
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

Only an explicit authorization for this wait permits an agent to use `wait --live --yes`. Sign-in, eligibility, and previous runs do not authorize spending compute units or claiming a runtime. Radar emits local events. Your integration handles any cross-agent messages.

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

## Consume events reliably

- `status TASK_ID --json` reads a local snapshot. `events --task TASK_ID --follow --json` streams one JSON object per line. Use `--after N` to resume after the last processed `seq`. A non-streaming read returns up to 500 events and a cursor. Prefix these commands with `./colab-radar`.
- Check `schema_version` (currently `1`), `mode`, `task_id`, `state`, `error_code`, and `claimable`. Timestamps include a UTC offset. Recheck current state before acting on a replayed event. Notification submission cannot confirm that anyone saw it.
- Use `kind` for the original command and `external` for ownership. A `wait` may end in `found`. A watch counts reads in `scans`, never in `attempts`. A short `ref` identifies a result within the same source. Do not use it to infer that another account or data source sees the same assignment.
- `cancel` stops future requests. `release` declines an unclaimed runtime. Only `released` confirms absence. For `protected` or `review`, [check the account manually](google.md#recovery).
- Exit codes describe command execution. **0** means handled, **1** an immediate stop or exhausted wait, **2** an error, and **130** interruption. Check the returned state even on success.

Keep runtime names, credentials, proxy responses, and notebook paths local. Use synthetic examples in public issues. Local programs running as the same user share a trust boundary.
