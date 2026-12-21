"""CLI entry point. Simulation, inspection and live consent are separate paths."""

from __future__ import annotations

import argparse
import sqlite3
import sys
import tempfile
import time
from contextlib import closing, nullcontext
from pathlib import Path

from . import __version__, attach, auth, macos, notebook, observe, relay
from .colab_cli import ColabCLI
from .display import HINTS, render, snapshot
from .domain import CLAIM_SECONDS, Fault, Runtime, Task, iso, targets, validate_limits
from .engine import Radar
from .google import Colab
from .sim import SCENARIOS, WATCH_SCENARIOS, Simulated
from .store import Store, data_root


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes untrusted arguments, including accidental secrets.
        raise Fault("invalid_args")


def parser():
    p = Parser(
        prog="colab-radar",
        description="Find or request a Google Colab GPU or TPU. Run demo to try it offline.",
        epilog="--json and --simulate can go before or after the command.",
        allow_abbrev=False,
    )
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--json", action="store_true", help="print structured results")
    p.add_argument("--simulate", action="store_true", help="use synthetic data, no network or credentials")
    commands = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name, help_text):
        return commands.add_parser(name, help=help_text, allow_abbrev=False)

    def models(cmd):
        devices = cmd.add_mutually_exclusive_group()
        devices.add_argument("--gpu", help="ordered GPU models (default A100), e.g. A100,L4")
        devices.add_argument("--tpu", help="ordered TPU models, e.g. V5E1,V6E1")
        if cmd.prog.split()[-1] in ("wait", "watch"):
            cmd.add_argument(
                "--return-to",
                choices=relay.DESTINATIONS,
                help="return to this tool call, or explicitly send a notice to a bound agent session",
            )

    add("menu", "interactive launcher, starting offline")
    add("demo", "run four temporary offline walkthroughs")
    add("account", "list GPU and TPU eligibility")
    for name, desc in (
        ("discover", "list assigned GPUs and TPUs without creating a task"),
        ("connect", "find a matching assignment and open it in Colab without starting a task"),
        ("watch", "notify on an existing assignment, never allocate or release"),
    ):
        cmd = add(name, desc)
        cmd.add_argument(
            "--source",
            choices=("cli", "api"),
            default="cli",
            help="official colab CLI (default) or Radar's Google API login",
        )
        models(cmd)
        cmd.add_argument("--scenario", choices=WATCH_SCENARIOS, help="offline only, requires --simulate")
        if name in ("connect", "watch"):
            cmd.add_argument("--ref", help="select a specific ref from discover")
        if name == "watch":
            cmd.add_argument("--interval-minutes", default=5, type=int, help="read interval, 5–300")
            cmd.add_argument("--max-minutes", default=300, type=int, help="read-only watch, 1–300")
            cmd.add_argument(
                "--once", action="store_true", help="check once now without a background worker"
            )
    for name, desc in (("plan", "preview settings locally"), ("wait", "start a bounded task")):
        cmd = add(name, desc)
        models(cmd)
        cmd.add_argument("--attempts", default=12, type=int, help="total attempts (1–12)")
        cmd.add_argument("--interval-minutes", default=10, type=int, help="request spacing (10–120)")
        cmd.add_argument("--max-minutes", default=120, type=int, help="overall wait (1–120)")
        if name == "wait":
            cmd.add_argument("--scenario", choices=SCENARIOS, help="offline scenario, requires --simulate")
            cmd.add_argument("--live", action="store_true", help="experimental, can consume compute units")
            cmd.add_argument("--yes", action="store_true", help="confirm this one authorized live wait")
    add("status", "inspect a task or the latest local task").add_argument("task_id", nargs="?")
    recv = add("receive", "wait locally for one task result in this calling thread")
    recv.add_argument("task_id")
    recv.add_argument("--timeout", type=int, default=300, help="local seconds to wait, 0–21600")
    add("return-check", "check a push destination without sending a message").add_argument(
        "target", choices=("codex", "claude-cloud")
    )
    events = add("events", "read local events in sequence order")
    events.add_argument("--after", type=int, default=0)
    events.add_argument("--task", dest="task_id")
    events.add_argument("--follow", action="store_true", help="stream events until interrupted")
    for name, desc in (
        ("claim", "take responsibility for one ready task"),
        ("cancel", "stop a watch or future allocation attempts"),
        ("release", "decline a ready task, subject to safety checks"),
        ("open", "recheck a claimed or external runtime and open it in Colab"),
        ("handoff", "verify a claimed or external runtime and show its private identifier"),
        ("confirm", "verify a training client's connection report from standard input"),
        ("resolve", "close a reviewed local record after checking Colab"),
    ):
        cmd = add(name, desc)
        cmd.add_argument("task_id")
        if name == "resolve":
            cmd.add_argument("--confirmed-gone", action="store_true", required=True)
    for name, label in (
        ("attach", "verify the GPU on a browser assignment and link a local agent"),
        ("exec", "execute one local Python script on an attached GPU"),
        ("upload", "copy one local file to /content on an attached GPU"),
        ("download", "save one file from /content to a new local file"),
        ("detach", "unlink an agent locally, leaving the browser runtime running"),
    ):
        cmd = add(name, label)
        cmd.add_argument("task_id")
        if name != "detach":
            flags = cmd.add_mutually_exclusive_group() if name == "attach" else cmd
            if name == "attach":
                flags.add_argument(
                    "--check",
                    action="store_true",
                    help="check the pinned local CLI version only, without connecting",
                )
            flags.add_argument(
                "--yes", action="store_true", help="authorize this one operation on the selected GPU"
            )
        if name == "exec":
            cmd.add_argument("--file", dest="local", type=Path, required=True, help="local .py file")
            cmd.add_argument(
                "--output", type=Path, help="save the script text output to a new private file"
            )
            cmd.add_argument("--timeout", type=int, default=300, help="script timeout in seconds (1–21600)")
        if name == "upload":
            cmd.add_argument("local", type=Path)
            cmd.add_argument("remote")
        if name == "download":
            cmd.add_argument("remote")
            cmd.add_argument("local", type=Path)
    add("advance", "move a simulation forward and run one check").add_argument("seconds", type=int)
    add("reset-demo", "close the current simulated record without touching Google")
    login = add("login", "authorize your own desktop OAuth client in a browser")
    login.add_argument("--client", type=Path, metavar="FILE", help="override the configured desktop client")
    login.add_argument("--manage", action="store_true", help="manage runtimes, including deletion")
    login.add_argument("--quota-project", help="optional Google Cloud quota project ID")
    add("logout", "remove local credentials from Keychain")
    add("notify-test", "submit one local test notification")
    add("agent", "manage the macOS worker").add_argument(
        "action", choices=("install", "status", "uninstall")
    )
    return p


def _parse(argv):
    global_args = [s for s in ("--json", "--simulate") if s in argv]
    args = parser().parse_args(global_args + [s for s in argv if s not in global_args])
    if hasattr(args, "tpu"):
        args.variant = "TPU" if args.tpu is not None else "GPU"
        args.model = args.tpu if args.tpu is not None else ("A100" if args.gpu is None else args.gpu)
    return args


def _emit(simulate, as_json, data):
    render({"schema_version": 1, "mode": "simulation" if simulate else "google", **data}, as_json)


def _radar(db, scenario=None, variant="GPU"):
    if db.simulate:
        return Radar(
            db, Simulated(db, scenario or "ready", variant), lambda title, body: scenario != "notify-error"
        )
    return Radar(db, Colab(auth.GoogleSession()), macos.notify)


def _reader(db, source, scenario=None, pinned=None, public_api=None, variant="GPU"):
    if db is not None and db.simulate:
        choice = "external" if scenario == "notify-error" else scenario or "external"
        return Simulated(db, choice, variant, source)
    if source == "cli":
        return ColabCLI(pinned, public_api=public_api)
    if source == "api":
        session = auth.GoogleSession()
        if not session.manage:
            raise Fault("manage_required")
        return Colab(session)
    raise Fault("invalid_args")


def _notify(db, scenario):
    if db.simulate:
        return lambda title, body: scenario != "notify-error"
    return macos.notify


def _watch_tick(db, task):
    notify = _notify(db, task.scenario)
    if task.state == "found":
        return observe.alert_found(db, task, notify)
    if db.now() >= task.deadline or task.checks >= task.limit:
        return observe.stop_watch(db, task, notify)
    try:
        reader = _reader(db, task.source, task.scenario, task.cli_path, task.cli_public_api, task.variant)
    except Fault as exc:
        return observe.stop_watch(db, task, notify, exc.code)
    return observe.scan(db, task, reader, notify)


def _watch(args, db):
    requested = targets(args.model)
    interval, duration = args.interval_minutes * 60, args.max_minutes * 60
    if db.current():
        raise Fault("already_running")
    if not (args.simulate or args.once or _worker_status()["healthy"]):
        raise Fault("agent_required")
    reader = _reader(db, args.source, args.scenario, variant=args.variant)
    task = observe.start_watch(
        db,
        reader,
        requested,
        source=args.source,
        interval=interval,
        duration=duration,
        ref=args.ref,
        once=args.once,
        scenario=args.scenario,
        variant=args.variant,
        route=args.route,
    )
    if args.simulate or args.once:
        observe.scan(db, task, reader, _notify(db, args.scenario))
    return snapshot(task, db.now())


def _handoff(db: Store, task: Task) -> Runtime:
    if task.external_ref:
        if task.state not in ("found", "connected"):
            raise Fault("external_runtime")
        reader = _reader(db, task.source, task.scenario, task.cli_path, task.cli_public_api, task.variant)
        return observe.external_runtime(task, reader)
    if task.state not in ("claimed", "connected") or task.kind != "wait":
        raise Fault("not_claimed")
    attempt = db.attempt(task)
    provider = _radar(db, task.scenario, task.variant).provider
    if provider.binding != task.binding:
        raise Fault("account_changed")
    remote = provider.get(attempt.name)
    if not remote or not attempt.proven(remote):
        raise Fault("unproven_owner")
    return remote


def _demo():
    steps = {}
    for label, scenario, claim, advances in (
        ("Claim before deadline", "ready", True, (599,)),
        ("Unclaimed after 10 min", "ready", False, (600,)),
        ("Existing activity", "in-use", False, (600,)),
        ("A100 full, L4 accepted", "fallback", True, (600,)),
    ):
        with tempfile.TemporaryDirectory() as temp, closing(Store(Path(temp), True, clock=lambda: 0)) as db:
            radar = _radar(db, scenario)
            with db.writer():
                task = radar.start("A100,L4" if scenario == "fallback" else "A100", scenario=scenario)
                for seconds in advances:
                    db.advance(seconds)
                    radar.tick(task)
                if claim:
                    radar.claim(db, task)
                chain = []
                for event in db.events():
                    if not chain or chain[-1] != event["state"]:
                        chain.append(event["state"])
                steps[label] = chain
    return {"steps": steps}


def _worker_status():
    status = macos.agent_status()
    try:
        age = time.time() - (data_root() / "worker.ok").stat().st_mtime
        recent = 0 <= age <= 150
    except OSError:
        recent = False
    status["healthy"] = (
        status["supported"] and status["loaded"] and status["current"] and not status["conflict"] and recent
    )
    return status


def _tick():
    # An idle tick uses neither Keychain nor network.
    with closing(Store(data_root(), False)) as db:
        (data_root() / "worker.ok").touch(mode=0o600)
        with db.writer():
            _progress(db)
        # No slow agent call may hold the worker's writer lock.
        relay.deliver(db)


def _progress(db):
    task = db.current()
    if task is None or task.next_at is None or task.next_at > db.now():
        return
    if task.kind == "watch" or task.state == "found":
        _watch_tick(db, task)
        return
    try:
        worker = _radar(db)
    except Fault as exc:
        task.checks += 1
        task.error = exc.code
        if task.checks >= 3:
            task.state, task.next_at = "review", None
        else:
            task.next_at = db.now() + 60
        db.save(task, exc.code)
        if task.checks in (1, 3):
            macos.notify("Check Colab", "Worker cannot access your login. Check runtime charges.")
        return
    worker.tick(task)


def _agent(action):
    if action != "status":
        with closing(Store(data_root(), False)) as db, db.writer():
            if db.current():
                raise Fault("active_task")
            try:
                if action == "install":
                    macos.install_agent()
                else:
                    macos.uninstall_agent()
                    (data_root() / "worker.ok").unlink(missing_ok=True)
            except RuntimeError:
                raise Fault("agent_failed") from None
    return _worker_status()


def _plan(args):
    validate_limits(args.attempts, args.interval_minutes * 60, args.max_minutes * 60)
    return dict(
        targets=targets(args.model),
        variant=args.variant,
        attempts=args.attempts,
        interval_minutes=args.interval_minutes,
        max_minutes=args.max_minutes,
        claim_seconds=CLAIM_SECONDS,
        creates_runtime=False,
        inventory="unknown",
        live_may_consume_cu=True,
    )


def _confirm(args):
    if args.simulate:
        if args.live or args.yes:
            raise Fault("mode_conflict")
        return
    if args.scenario:
        raise Fault("simulation_only")
    if not args.live:
        raise Fault("live_confirmation_required")
    if not args.yes:
        if args.json or not sys.stdin.isatty():
            raise Fault("live_confirmation_required")
        _emit(False, False, _plan(args))
        print("Experimental. Claim before connecting. An unclaimed runtime may be deleted with all files.")
        print("Keep your Mac online. If cleanup cannot be verified, charges may continue.")
        if input("Type WAIT to authorize this one task: ").strip() != "WAIT":
            raise Fault("live_confirmation_required")
    if not _worker_status()["healthy"]:
        raise Fault("agent_required")


def _events(args, db):
    seq = args.after
    if not args.follow:
        rows = db.events(seq, args.task_id)
        if args.json:
            _emit(db.simulate, True, {"events": rows, "cursor": rows[-1]["seq"] if rows else seq})
        else:
            for row in rows:
                _emit(db.simulate, False, {"type": "event", **row})
            if not rows:
                print("No events.")
        return
    while True:
        for event in db.events(seq, args.task_id):
            seq = event["seq"]
            _emit(db.simulate, args.json, {"type": "event", **event})
        time.sleep(0.5)


def _mutate(args, db):
    cmd = args.command
    if cmd in ("login", "logout"):
        active = db.current()
        if active and not (cmd == "login" and active.state == "review"):
            raise Fault("active_task")
        if cmd == "login":
            auth.login(args.client or auth.configured_client(), args.manage, args.quota_project)
            return {"authorized": True, "scope": "manage" if args.manage else "read-only"}
        auth.logout()
        return {"local_credentials_removed": True}
    if cmd == "watch":
        return _watch(args, db)
    if cmd == "connect":
        # A one-shot browser launch may never bypass an active job's claim barrier.
        if db.current():
            raise Fault("already_running")
        observe.validate_ref(args.ref)
        requested = targets(args.model)
        reader = _reader(db, args.source, args.scenario, variant=args.variant)
        outcome = notebook.connect(
            reader, requested, source=args.source, variant=args.variant, ref=args.ref, simulate=db.simulate
        )
        return {**outcome, "source": args.source, "creates_runtime": False}
    if cmd == "wait":
        if db.current():
            raise Fault("already_running")
        scenario = (args.scenario or "ready") if args.simulate else None
        radar = _radar(db, scenario, args.variant)
        if not db.simulate and not radar.provider.session.manage:
            raise Fault("manage_required")
        task = radar.start(
            args.model,
            attempts=args.attempts,
            duration=args.max_minutes * 60,
            interval=args.interval_minutes * 60,
            scenario=scenario,
            defer=not db.simulate,
            variant=args.variant,
            route=args.route,
        )
        return snapshot(task, db.now())
    if cmd in ("advance", "reset-demo"):
        if not args.simulate:
            raise Fault("simulation_only")
        task = db.task()
        if cmd == "advance":
            db.advance(args.seconds)
            if task.kind == "watch" or task.state == "found":
                if task.next_at is not None and task.next_at <= db.now():
                    _watch_tick(db, task)
            else:
                _radar(db, task.scenario, task.variant).tick(task)
        elif task.active:
            task.state, task.next_at, task.error = "closed", None, None
            db.save(task, "simulation_reset")
        return snapshot(task, db.now())
    if not args.task_id:
        raise Fault("task_not_found")
    task = db.task(args.task_id)
    if (task.kind == "watch" or task.external_ref) and cmd in ("claim", "release", "resolve"):
        raise Fault("external_runtime")
    if cmd == "claim":
        Radar.claim(db, task)
    elif cmd == "cancel":
        Radar.cancel(db, task)
    elif cmd == "release":
        _radar(db, task.scenario, task.variant).release(task)
    elif cmd == "resolve":
        _radar(db, task.scenario, task.variant).resolve(task)
    elif cmd == "open":
        remote = _handoff(db, task)
        if not db.simulate:
            notebook.launch(remote.name if task.source == "cli" else remote.endpoint)
        return {**snapshot(task, db.now()), "browser_requested": not db.simulate}
    elif cmd == "handoff":
        remote = _handoff(db, task)
        return {**snapshot(task, db.now()), "runtime_name": remote.name, "ref": remote.ref}
    elif cmd == "confirm":
        observe.confirm(db, task, _handoff(db, task), args.receipt, _notify(db, task.scenario))
    else:
        raise Fault("invalid_args")
    return snapshot(task, db.now())


def _dispatch(args):
    cmd = args.command
    if cmd == "demo":
        return _demo()
    if cmd == "plan":
        return _plan(args)
    if cmd == "return-check":
        if args.simulate:
            raise Fault("mode_conflict")
        relay.contact(relay.route_for(args.target, False))
        return {"destination": args.target, "agent_available": True, "message_sent": False}
    if args.simulate and cmd in ("login", "logout", "agent", "notify-test"):
        raise Fault("mode_conflict")
    if cmd in ("discover", "watch", "connect") and args.scenario and not args.simulate:
        raise Fault("simulation_only")
    if cmd == "confirm":
        # Do not hold the writer lock while a client prepares its report.
        if sys.stdin.isatty():
            raise Fault("invalid_receipt")
        line = sys.stdin.readline(2049)
        if len(line) > 2048:
            raise Fault("invalid_receipt")
        args.receipt = observe.read_receipt(line)
    if cmd == "agent":
        return _agent(args.action)
    if cmd == "notify-test":
        if not macos.notify("Colab Radar", "Test notification only. No GPU was requested."):
            raise Fault("notification_failed")
        return {"submitted": True, "delivery_confirmed": False}
    if cmd == "discover":
        requested = targets(args.model)
        # No live task store or worker is needed to inspect the current assignment list.
        with closing(Store(data_root(), True)) if args.simulate else nullcontext() as db:
            inventory = _reader(db, args.source, args.scenario, variant=args.variant).inventory()
            return observe.discovery(
                inventory, requested, args.source, db.now() if db else time.time(), args.variant
            )
    with closing(Store(data_root(), args.simulate)) as db:
        if cmd in ("wait", "watch"):
            if cmd == "wait":
                _plan(args)
                _confirm(args)
            else:
                targets(args.model)
                observe.validate_watch(args.interval_minutes * 60, args.max_minutes * 60, args.ref)
            if db.current():
                raise Fault("already_running")
            args.route = relay.route_for(args.return_to, args.simulate)
            if args.route and args.return_to != "caller" and not args.simulate:
                relay.contact(args.route)
        if cmd in ("attach", "detach", "exec", "upload", "download"):
            # Long scripts must not hold the worker's writer lock. A linked
            # task occupies the single active slot until an explicit detach.
            with db.lock("agent.lock"):
                with db.writer() if cmd in ("attach", "detach") else nullcontext():
                    task = attach.perform(db, args)
                return {
                    **snapshot(task, db.now()),
                    "operation": "check" if cmd == "attach" and args.check else cmd,
                    "creates_runtime": False,
                    "releases_runtime": False,
                }
        if cmd == "receive":
            task, timed_out = relay.receive(db, args.task_id, args.timeout)
            return {**snapshot(task, db.now()), "receive_timed_out": timed_out}
        if cmd == "account":
            account = _radar(db).provider.account()
            return {
                "tier": account.tier,
                "scope": "manage" if account.manage else "read-only",
                "inventory": "unknown",
                "checked_at": iso(db.now()),
                "specs": [
                    {k.variant.lower(): k.gpu, "variant": k.variant, "shape": k.shape, "eligible": value}
                    for k, value in account.specs.items()
                ],
            }
        if cmd == "events":
            _events(args, db)
            return None
        if cmd == "status":
            try:
                active = db.current() if args.task_id is None else None
                return snapshot(active or db.task(args.task_id), db.now())
            except Fault as exc:
                if exc.code != "task_not_found" or args.task_id is not None:
                    raise
                return {"state": "idle", "next_action": "No task yet. Run demo or plan."}
        with db.writer():
            result = _mutate(args, db)
        if (cmd == "wait" or (cmd == "watch" and not args.once)) and not db.simulate:
            macos.wake_agent()
        if result.get("return_status") == "queued":
            relay.deliver(db, result["task_id"])
            # Keep command-specific fields, including handoff and browser results.
            result["return_status"] = db.task(result["task_id"]).return_status
            return result
        if cmd in ("wait", "watch") and args.return_to == "caller" and not db.simulate:
            task, timed_out = relay.receive(db, result["task_id"], args.max_minutes * 60 + 120)
            return {**snapshot(task, db.now()), "receive_timed_out": timed_out}
        return result


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        parser().print_help()
        return 0
    internal = argv == ["_tick"]
    sim = "--simulate" in argv
    auth.quiet_oauth_logs()
    try:
        if internal:
            _tick()
            return 0
        args = _parse(argv)
        sim = args.simulate or args.command == "demo"
        if args.command == "menu":
            if args.simulate or args.json:
                raise Fault("mode_conflict")
            from .menu import menu

            return menu(main)
        result = _dispatch(args)
        if result is not None:
            _emit(sim, args.json, result)
        if args.command in ("wait", "watch") and result.get("state") in ("stopped", "review", "expired"):
            return 1
        return 0
    except (KeyboardInterrupt, EOFError):
        return 130
    except BrokenPipeError:
        return 0
    except Fault as exc:
        code = exc.code
    except (OSError, sqlite3.Error):
        code = "storage_error"
    except Exception:
        # Never expose a traceback containing OAuth data, HTTP bodies, paths, or notebook names.
        code = "internal_error"
    if not internal:
        _emit(
            sim,
            "--json" in argv,
            {
                "type": "error",
                "error_code": code,
                "message": HINTS.get(code, "Check status and the troubleshooting guide."),
            },
        )
    return 2
