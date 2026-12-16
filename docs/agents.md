# Using the CLI from a local agent

Use the same flags and task IDs as a person would use. An AI client can run the CLI locally. No model is needed to watch time or keep a task moving.

- `plan` is offline. `account` reads eligibility using the existing login. `status` reads the latest local task, or a specific local task ID. `events` reads local history. None of these creates or deletes a runtime.
- Use `--simulate` on every command for an isolated simulation. The simulation has its own persistent clock and never opens Keychain. Simulated notification submission records a local event.
- `--json` returns one JSON object with `schema_version` 1 and a mode. With `events --follow --json`, each line is an independent event. Use `events --after N` to resume after sequence number N. Non-streaming reads return up to 500 events and a cursor.
- Treat `state`, `task_id`, `claimable` and `error_code` as machine-readable. Display text is for people. Times are ISO 8601 with a UTC offset. An event confirms a state transition, not delivery to a human.
- Exit 0 indicates a handled command. Exit 1 indicates an immediate stop or exhausted wait. Exit 2 indicates an error. Exit 130 indicates interruption. A successful command may still describe a pending operation or a task needing review. Always inspect the result.

## Rehearsal

```sh
./colab-radar plan --gpu A100,L4 --json
./colab-radar wait --simulate --scenario pending --json
./colab-radar advance 60 --simulate --json
./colab-radar events --simulate --json
```

Use the returned task ID. `claim` accepts responsibility for cost and cleanup. `release` declines an unclaimed instance. `cancel` stops further requests. `handoff` verifies the claimed instance and returns its resource name. `reset-demo --simulate` closes an unfinished simulation.

## Live boundaries

A user must authorize the real target list, attempt budget and duration. Only then may an agent use `wait --live --yes` to start that single task. Never infer authorization from asking for status, signing in, a prior run or finding a GPU. Do not automatically claim a runtime without permission. Do not repeatedly submit waits after a stop or an error.

Prefer a local event listener. A `ready` result has a finite `claim_by`. Recheck `claimable` before claiming. A `claimed` result ends automatic cleanup. A `protected` or `review` result requires human attention. Never report release while state is `checking` or `deleting`. Never send raw credentials, proxy responses, notebook paths or private runtime names to a chat or issue. Treat the local user account as the trust boundary.
