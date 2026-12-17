"""CLI entry point. Simulation, inspection and live consent are separate paths."""

from __future__ import annotations

import argparse
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from . import __version__, auth, macos
from .display import HINTS, render, snapshot
from .domain import CLAIM_SECONDS, Fault, iso, targets, validate_limits
from .engine import Radar
from .google import Colab
from .sim import SCENARIOS, Simulated
from .store import Store, data_root


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes untrusted arguments, including accidental secrets.
        raise Fault("invalid_args")


def parser():
    p = Parser(
        prog="colab-radar",
        description="Wait for a GPU on Google Colab. Run demo to try it offline.",
        epilog="--json and --simulate can go before or after the command.",
        allow_abbrev=False,
    )
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--json", action="store_true", help="print structured results")
    p.add_argument("--simulate", action="store_true", help="use synthetic data, no network or credentials")
    commands = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name, help_text):
        return commands.add_parser(name, help=help_text, allow_abbrev=False)

    add("menu", "interactive launcher, starting offline")
    add("demo", "run four temporary offline walkthroughs")
    add("account", "list eligible GPU specs, not current inventory")
    for name, desc in (("plan", "preview settings locally"), ("wait", "start a bounded task")):
        cmd = add(name, desc)
        cmd.add_argument("--gpu", default="A100", help="ordered candidates, e.g. A100,L4")
        cmd.add_argument("--attempts", default=12, type=int, help="total attempts (1–12)")
        cmd.add_argument("--interval-minutes", default=10, type=int, help="request spacing (10–120)")
        cmd.add_argument("--max-minutes", default=120, type=int, help="overall wait (1–120)")
        if name == "wait":
            cmd.add_argument("--scenario", choices=SCENARIOS, help="offline scenario, requires --simulate")
            cmd.add_argument("--live", action="store_true", help="experimental, can consume compute units")
            cmd.add_argument("--yes", action="store_true", help="confirm this one authorized live wait")
    add("status", "inspect a task or the latest local task").add_argument("task_id", nargs="?")
    events = add("events", "read local events in sequence order")
    events.add_argument("--after", type=int, default=0)
    events.add_argument("--task", dest="task_id")
    events.add_argument("--follow", action="store_true", help="stream events until interrupted")
    for name, desc in (
        ("claim", "take responsibility for one ready task"),
        ("cancel", "stop future allocation attempts"),
        ("release", "decline a ready task, subject to safety checks"),
        ("handoff", "show the exact runtime name only after claim"),
        ("resolve", "close a reviewed local record after checking Colab"),
    ):
        cmd = add(name, desc)
        cmd.add_argument("task_id")
        if name == "resolve":
            cmd.add_argument("--confirmed-gone", action="store_true", required=True)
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
    return parser().parse_args(global_args + [s for s in argv if s not in global_args])


def _emit(simulate, as_json, data):
    render({"schema_version": 1, "mode": "simulation" if simulate else "google", **data}, as_json)


def _radar(db, scenario=None):
    if db.simulate:
        return Radar(db, Simulated(db, scenario or "ready"), lambda title, body: scenario != "notify-error")
    return Radar(db, Colab(auth.GoogleSession()), macos.notify)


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
    # Only the LaunchAgent calls this path. An idle tick uses neither Keychain nor network.
    with closing(Store(data_root(), False)) as db:
        (data_root() / "worker.ok").touch(mode=0o600)
        with db.writer():
            task = db.current()
            if task is None or task.next_at is None or task.next_at > db.now():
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
        targets=targets(args.gpu),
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
    if cmd == "wait":
        _plan(args)
        _confirm(args)
        if db.current():
            raise Fault("already_running")
        scenario = (args.scenario or "ready") if args.simulate else None
        radar = _radar(db, scenario)
        if not db.simulate and not radar.provider.session.manage:
            raise Fault("manage_required")
        task = radar.start(
            args.gpu,
            attempts=args.attempts,
            duration=args.max_minutes * 60,
            interval=args.interval_minutes * 60,
            scenario=scenario,
            defer=not db.simulate,
        )
        return snapshot(task, db.now())
    if cmd in ("advance", "reset-demo"):
        if not args.simulate:
            raise Fault("simulation_only")
        task = db.task()
        if cmd == "advance":
            db.advance(args.seconds)
            _radar(db, task.scenario).tick(task)
        elif task.active:
            task.state, task.next_at, task.error = "closed", None, None
            db.save(task, "simulation_reset")
        return snapshot(task, db.now())
    if not args.task_id:
        raise Fault("task_not_found")
    task = db.task(args.task_id)
    if cmd == "claim":
        Radar.claim(db, task)
    elif cmd == "cancel":
        Radar.cancel(db, task)
    elif cmd == "release":
        _radar(db, task.scenario).release(task)
    elif cmd == "resolve":
        _radar(db, task.scenario).resolve(task)
    elif cmd == "handoff":
        if task.state != "claimed":
            raise Fault("not_claimed")
        attempt = db.attempt(task)
        provider = _radar(db, task.scenario).provider
        if provider.binding != task.binding:
            raise Fault("account_changed")
        remote = provider.get(attempt.name)
        if not remote or not attempt.proven(remote):
            raise Fault("unproven_owner")
        return {**snapshot(task, db.now()), "runtime_name": remote.name}
    else:
        raise Fault("invalid_args")
    return snapshot(task, db.now())


def _dispatch(args):
    cmd = args.command
    if cmd == "demo":
        return _demo()
    if cmd == "plan":
        return _plan(args)
    if args.simulate and cmd in ("login", "logout", "agent", "notify-test"):
        raise Fault("mode_conflict")
    if cmd == "agent":
        return _agent(args.action)
    if cmd == "notify-test":
        if not macos.notify("Colab Radar", "Test notification only. No GPU was requested."):
            raise Fault("notification_failed")
        return {"submitted": True, "delivery_confirmed": False}
    with closing(Store(data_root(), args.simulate)) as db:
        if cmd == "account":
            account = _radar(db).provider.account()
            return {
                "tier": account.tier,
                "scope": "manage" if account.manage else "read-only",
                "inventory": "unknown",
                "checked_at": iso(db.now()),
                "specs": [
                    {"gpu": k.gpu, "shape": k.shape, "eligible": value}
                    for k, value in account.specs.items()
                ],
            }
        if cmd == "events":
            _events(args, db)
            return None
        if cmd == "status":
            try:
                return snapshot(db.task(args.task_id), db.now())
            except Fault as exc:
                if exc.code != "task_not_found" or args.task_id is not None:
                    raise
                return {"state": "idle", "next_action": "No task yet. Run demo or plan."}
        with db.writer():
            result = _mutate(args, db)
        if cmd == "wait" and not db.simulate:
            macos.wake_agent()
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
            if args.command == "wait" and result.get("state") in ("stopped", "review", "expired"):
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
