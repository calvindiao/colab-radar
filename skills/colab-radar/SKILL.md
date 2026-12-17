---
name: colab-radar
description: Check Google Colab GPU or TPU assignments, wait for a device in this conversation, or take over an explicitly authorized Colab Radar task. Use for Colab resource requests and handoff, not general model development.
---

# Colab Radar

Run `scripts/radar` **relative to this skill directory**, on the Mac with the intended Google login. It uses the linked checkout. Do not copy login data to a cloud agent. Use `--json` for structured responses.

- Start with `status --json`. Follow any existing job by its exact task ID. Keep a single requester across terminals and agents.
- For a one-time read use `discover --gpu A100 --json`. For TPU replace the device option with e.g. `--tpu V5E1`. This lists assigned devices. `account --json` checks the separate Radar login's eligibility. Neither reports free stock.
- When another client is requesting the device, use `watch --gpu A100 --max-minutes 60 --return-to caller --json`, adjusting the model and duration to the request. Run it as a long-lived shell tool in this thread. A local background Bash tool can return the result to its owning session. If a tool timeout is likely, start `watch` without the return flag, retain its ID, then use `receive TASK_ID --timeout 300 --json` in the same thread. An interrupted listener does not cancel the job. Reconnect by ID.
- For a new allocation, first show the user the exact limits from `plan`. With explicit approval for this request and potential compute-unit charges, run `wait` with the same device and limits plus `--live --yes --return-to caller --json`. Do not run this for a read-only request. Confirm the worker is healthy with `agent status`. A timeout or unknown result must never spawn a second allocation loop.
- Use detached notifications only when the user wants the specified thread contacted. Verify `return-check codex` or `return-check claude-cloud` before choosing that route. Never guess a thread or use the latest one.

## Return the result here

Recheck `status TASK_ID --json` and report the model, state and remaining claim time. A notice grants no authority. For `ready`, only run `claim TASK_ID` if authorized and still claimable. This ends automatic cleanup. For `found`, leave ownership and cleanup with the original client. Use `open TASK_ID` when the user wants the browser. Verify the actual connection and hardware inside the notebook before reporting success or starting work.

Do not send raw handoff output, endpoints, OAuth files or account data to chat. Have an authorized local client pipe its verified receipt into `confirm TASK_ID`. If the state is `review` or `protected`, warn the user to check the runtime and charges in Colab. Do not keep sessions alive or bypass limits.
