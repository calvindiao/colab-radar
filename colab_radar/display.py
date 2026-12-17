"""Public views use an allowlist. Do not serialize task or API objects directly."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .domain import Task, iso

ACTIONS = {
    "watching": "Listening for an existing assignment. This watch never creates or releases a runtime.",
    "found": "External runtime. Use handoff to verify it. The original owner remains responsible for cleanup.",
    "connected": "The client reported a connection. End the runtime in the original client when finished.",
    "waiting": "Waiting for the next eligible attempt. Cancel to stop.",
    "creating": "Checking the original request. Do not create another runtime.",
    "ready": "Claim to take responsibility for the runtime, or release to decline.",
    "checking": "Checking ownership and activity. The runtime may still incur charges.",
    "deleting": "Confirming release. Check Colab if this remains unresolved.",
    "review": "Check Colab manually. Allocation or release is unconfirmed and charges may continue.",
    "claimed": "Automatic release is off. Connect to this runtime and end it yourself when done.",
    "protected": "Activity detected. No automatic deletion. Check Colab for ongoing charges.",
    "released": "Runtime confirmed absent. No more attempts.",
    "expired": "The wait budget is exhausted. No more attempts.",
    "stopped": "Check the reason before starting another wait.",
    "cancelled": "No further requests.",
    "closed": "Manually reviewed. No deletion performed.",
}

HINTS = {
    "cli_missing": "Install google-colab-cli and run colab sessions once, or select --source api.",
    "cli_untrusted": "Check the colab executable path, owner and permissions. Start a fresh watch after reinstalling.",
    "cli_timeout": "The Colab CLI timed out. Check its login and network before starting a new watch.",
    "cli_preference": "Set COLAB_CLI_PUBLIC_API to true or false, or unset it to use the CLI settings.",
    "cli_output": "Unrecognized Colab CLI output. No assignment was inferred.",
    "cli_unavailable": "Run colab sessions in a private terminal and check the CLI version and login.",
    "cli_login": "Sign in with colab sessions in a private terminal. Do not paste authorization codes here.",
    "invalid_watch": "Use a 5–300 minute read interval and a 1–300 minute watch duration.",
    "invalid_ref": "Choose the full reference from discover.",
    "multiple_matches": "Several runtimes match. Run discover, then watch --once --ref REF.",
    "external_runtime": "A watch cannot claim or delete an external runtime. Use the original client.",
    "runtime_changed": "The original runtime or its configuration changed. Check the original client.",
    "invalid_receipt": "Pipe one JSON record with runtime_name, gpu and memory_mib from the connected client.",
    "receipt_mismatch": "Client report does not match the original runtime. Verify the connection.",
    "already_running": "One task is still open. Run status first.",
    "manage_required": "Sign in with login --manage to request runtime management.",
    "login_required": "Run colab-radar login to sign in with Google.",
    "client_required": "Set up a desktop client once (docs/google.md) or use login --client FILE.",
    "google_extra_required": "Install the optional Google dependencies. See the setup guide.",
    "mac_required": "Google login and Keychain storage require macOS.",
    "invalid_client": "Use the downloaded Desktop OAuth client JSON outside the repository.",
    "auth_failed": "Authorization failed, was denied or timed out. Check your desktop client.",
    "reauth_required": "Google authorization could not be refreshed. Check Colab, then sign in again.",
    "keychain_unavailable": "Unlock your login keychain and check its permissions.",
    "existing_runtime": "An existing runtime was found. No new allocation or deletion.",
    "unknown_gpu": "A requested standard GPU is not listed. Run account to see available specs.",
    "ineligible": "Your account cannot request one of these specs.",
    "invalid_limits": "Use 1–12 attempts, a 10–120 minute interval and a 1–120 minute wait.",
    "invalid_gpu": "Specify GPU models such as A100 or A100,L4.",
    "duplicate_gpu": "Specify each GPU only once.",
    "capacity": "No capacity was reported for this attempt.",
    "access_denied": "Google refused access. Check the enabled API, permission scopes and quota project.",
    "quota": "Quota or runtime limit reached. No further requests.",
    "rate_limit": "Rate limited. Further attempts are delayed or stopped.",
    "refused": "The service rejected allocation. No automatic retry for an ambiguous reason.",
    "agent_required": "Install the worker and check agent status for a recent heartbeat.",
    "agent_failed": "The LaunchAgent operation failed. Check agent status and conflicting entries.",
    "notification_failed": "Notification request failed. Check macOS notification permissions.",
    "live_confirmation_required": "Preview with plan. Live allocation requires wait --live and explicit consent.",
    "simulation_only": "This action requires --simulate.",
    "mode_conflict": "Do not combine real and simulation options.",
    "busy": "A worker is writing. Retry the local command shortly.",
    "task_not_found": "No matching task in this mode. Verify its ID and simulation flag.",
    "account_changed": "The login changed. Check the original account manually.",
    "scope_denied": "The requested permission or offline access was not granted.",
    "no_review": "Only tasks awaiting manual review can be resolved.",
    "invalid_response": "Unexpected service response. No availability was inferred.",
    "activity_unknown": "Could not verify activity. Check the runtime in Colab.",
    "release_unconfirmed": "Check the original runtime. Charges may continue.",
    "allocation_unknown": "Allocation uncertain. Do not request another GPU.",
    "claim_closed": "The claim window has closed or this task is not ready.",
    "cannot_cancel": "Only waiting or in-flight jobs can be cancelled. Use release for a ready task.",
    "cannot_release": "Only unclaimed ready tasks can be declined.",
    "not_claimed": "Claim this task before requesting a handoff.",
    "active_task": "Finish or review the active task first. Check status.",
    "unproven_owner": "Ownership could not be proven. Inspect Colab manually.",
    "uncertain": "The service response was inconclusive. Check status before retrying.",
    "unsafe_storage": "A private data directory is required.",
    "storage_error": "Cannot access local state. Check storage and permissions.",
    "invalid_args": "Invalid arguments. Run colab-radar --help.",
    "invalid_advance": "Advance simulation by 1–86400 seconds.",
}


def snapshot(task: Task, now: float) -> dict:
    action = ACTIONS[task.state]
    if task.state == "ready" and now >= task.claim_by:
        action = "Claim window closed. Release checks are pending."
    elif task.cancelling and task.state == "creating":
        action = "Cancelled. Still checking the original request for a late allocation."
    elif task.kind == "watch" and task.state == "expired":
        action = "Watch finished without a matching assignment. No runtime was requested."
    return {
        "task_id": task.task_id,
        "kind": task.kind,
        "source": task.source,
        "external": bool(task.external_ref),
        "ref": task.external_ref,
        "shape": task.shape,
        "connection_reported_at": iso(task.confirmed_at),
        "connection_notification_submitted": task.report_notified,
        "client_memory_mib": task.memory_mib,
        "scans": task.checks if task.kind == "watch" else None,
        "scan_limit": task.limit if task.kind == "watch" else None,
        "state": task.state,
        "targets": task.targets,
        "gpu": task.gpu,
        "attempts": task.attempts,
        "attempt_limit": task.limit if task.kind == "wait" else 0,
        "claim_by": iso(task.claim_by),
        "wait_until": iso(task.deadline),
        "next_attempt_at": iso(task.next_at) if task.state == "waiting" else None,
        "next_check_at": iso(task.next_at),
        "error_code": task.error,
        "next_action": action,
        "notification_submitted": task.notified,
        "claimable": task.state == "ready" and now < task.claim_by,
    }


def local_time(stamp):
    return datetime.fromisoformat(stamp).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def render(data, as_json=False):
    if as_json:
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")), flush=True)
        return
    simulated = data["mode"] == "simulation"
    command = "./colab-radar" if Path("colab-radar").is_file() else "colab-radar"
    marker = "OFFLINE SIMULATION" if simulated else "GOOGLE"
    if data.get("type") == "event":
        print(
            f"[{marker}] {data['seq']:>3}  {local_time(data['at'])}  {data['task_id']}  "
            f"{data['state']:<12}  {data['code']}",
            flush=True,
        )
        return
    print(f"Colab Radar  ·  {marker}")
    if data.get("type") == "error":
        print(f"  {data['error_code']}  ·  {data['message']}")
    elif "steps" in data:
        print("  No network, credentials, real GPU or persistent changes.\n")
        for name, states in data["steps"].items():
            print(f"  {name:<24}  {' → '.join(states)}")
        print(f"\n  Try  {command} wait --simulate  to control a simulated task.")
    elif "assigned_count" in data:
        print(f"  Assigned runtimes: {data['assigned_count']}  ·  source: {data['source']}  ·  read only")
        for gpu in data["gpus"]:
            marker = "match" if gpu["matches"] else "other"
            print(f"  {gpu['gpu']:<12} {gpu['shape']:<12} {gpu['ref']}  {marker}")
        if not data["gpus"]:
            print("  No assigned GPUs seen. This is not a capacity check.")
    elif "specs" in data:
        print(f"  Colab tier {data['tier']}  ·  {data['scope']}  ·  inventory unknown")
        for item in data["specs"]:
            label = "eligible" if item["eligible"] else "not eligible"
            print(f"  {item['gpu']:<12} {item['shape']:<12} {label}")
    elif "claim_seconds" in data:
        print(f"  GPUs   {' → '.join(data['targets'])}  ·  one runtime at a time")
        print(
            f"  Wait   ≤ {data['max_minutes']} min  ·  ≤ {data['attempts']} attempts"
            f"  ·  ≥ {data['interval_minutes']} min apart"
        )
        print("  Claim  10 min after allocation. Unclaimed idle runtimes are checked for release.")
        print("  Preview only. No allocation. Live requests may consume compute units immediately.")
    elif "task_id" in data:
        counter = (
            f"scan {data['scans']}/{data['scan_limit']}"
            if data["kind"] == "watch"
            else f"attempt {data['attempts']}/{data['attempt_limit']}"
        )
        print(f"  {data['state'].upper()}  ·  {data['gpu'] or '—'}  ·  {data['task_id']}  ·  {counter}")
        if data.get("external"):
            print(f"  External  {data['ref']}  ·  {data['source']}  ·  no automatic release")
            if data["state"] == "found" and not data["notification_submitted"]:
                print("  Notification not submitted. Check status manually.")
        if data.get("client_memory_mib"):
            print(
                f"  Client reported  {data['client_memory_mib']} MiB  ·  {local_time(data['connection_reported_at'])}"
            )
            if data.get("connection_notification_submitted") is False:
                print("  Connection recorded. The notification could not be submitted.")
        if data.get("error_code"):
            code = data["error_code"]
            print(f"  {code}  {HINTS.get(code, '')}")
        if data.get("next_attempt_at"):
            print("  Next attempt  " + local_time(data["next_attempt_at"]))
        elif data["state"] == "watching":
            print("  Next check    " + local_time(data["next_check_at"]))
        if data.get("claimable"):
            print("  Claim by      " + local_time(data["claim_by"]))
            flag = " --simulate" if simulated else ""
            print(
                f"  {command} claim {data['task_id']}{flag}   |   {command} release {data['task_id']}{flag}"
            )
            if not data["notification_submitted"]:
                print("  Notification not submitted. The deadline is unchanged.")
        if data.get("runtime_name"):
            print("  Runtime  " + data["runtime_name"])
        print("  " + data["next_action"])
        if simulated and data.get("next_check_at"):
            delay = 300 if data["kind"] == "watch" else 600
            print(f"  Simulated time controls  ·  {command} advance {delay} --simulate")
    else:
        for key, value in data.items():
            if key not in ("mode", "type", "schema_version"):
                print(f"  {key.replace('_', ' '):<18} {value}")
