# Using Colab Radar from a local agent

Give **one process** responsibility for requesting a runtime. A person or an authorized training client can follow the same task by ID. Radar's macOS worker manages the clock. A model only needs to act when the task changes state.

[Quick start](../README.md) · [Google setup](google.md) · [Recovery](google.md#recovery) · [Privacy](../SECURITY.md)

## Rehearse the handoff offline

Use a shell in the project directory. If you have an unfinished simulation, inspect it with `./colab-radar status --simulate` first. Use `./colab-radar reset-demo --simulate` to close it when finished. Simulation uses a separate database and clock, and never opens Keychain.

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
| `claimed` | Stop requesting. A claim means someone accepted responsibility for cleanup. | Run `handoff`, connect to that exact resource, and verify the hardware. Confirm the connection to the requester. |
| Work finished or connection failed | Keep further allocations stopped. | Check the original runtime and end it in your client when safe. |

Only an explicit authorization for this wait permits an agent to use `wait --live --yes`. Sign-in, eligibility, and previous runs do not authorize spending compute units or claiming a runtime. Radar emits local events. Your integration handles any cross-agent messages.

Run this optional check **inside the connected GPU runtime** before reporting a successful handoff. An A100 label alone does not establish GPU memory capacity.

```sh
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
```

If another tool obtained a GPU first, Radar may stop with `existing_runtime`. Ask its owner to verify and manage it. A matching GPU model does not prove ownership. Never try to claim or release an external runtime through Radar.

## Consume events reliably

- `status TASK_ID --json` reads a local snapshot. `events --task TASK_ID --follow --json` streams one JSON object per line. Use `--after N` to resume after the last processed `seq`. A non-streaming read returns up to 500 events and a cursor. Prefix these commands with `./colab-radar`.
- Check `schema_version` (currently `1`), `mode`, `task_id`, `state`, `error_code`, and `claimable`. Timestamps include a UTC offset. Recheck current state before acting on a replayed event. Notification submission cannot confirm that anyone saw it.
- `cancel` stops future requests. `release` declines an unclaimed runtime. Only `released` confirms absence. For `protected` or `review`, [check the account manually](google.md#recovery).
- Exit codes describe command execution. **0** means handled, **1** an immediate stop or exhausted wait, **2** an error, and **130** interruption. Check the returned state even on success.

Keep runtime names, credentials, proxy responses, and notebook paths local. Use synthetic examples in public issues. Local programs running as the same user share a trust boundary.
