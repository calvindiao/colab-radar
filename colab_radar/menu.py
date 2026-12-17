"""Small interactive launcher. Reuse the CLI, including all live safety checks."""

from __future__ import annotations

import shlex
from contextlib import closing
from datetime import datetime

from .auth import default_client
from .domain import Fault
from .store import Store, data_root

LABELS = {
    "watching": "只读监看已有实例",
    "found": "已发现外部实例",
    "connected": "客户端已报告连接",
    "waiting": "等待下次申请",
    "creating": "正在核实申请",
    "ready": "等待接手",
    "claimed": "已接手",
    "cancelled": "已取消",
    "released": "已确认释放",
    "checking": "检查使用情况",
    "deleting": "核实释放结果",
    "protected": "发现活动，已保护",
    "review": "请人工检查，可能仍在计费",
    "stopped": "已停止",
    "expired": "等待已到期",
    "closed": "已关闭",
}


def _latest(sim):
    root = data_root()
    mode = "simulation" if sim else "google"
    if not (root / mode / "radar.sqlite3").is_file():
        return None
    with closing(Store(root, sim)) as db:
        try:
            return db.task()
        except Fault as exc:
            if exc.code != "task_not_found":
                raise
            return None


def menu(run):
    sim, chinese = True, True

    def tr(zh, en):
        return zh if chinese else en

    while True:
        t = _latest(sim)
        mode = (
            tr("离线模拟 · 不连接 Google", "Offline · no Google access")
            if sim
            else tr("Google · 实验版，申请可能计费", "Google · experimental, live requests can cost CU")
        )
        print(f"\n  Colab Radar   /   {mode}")
        print("  " + "─" * 53)
        if t:
            print(f"  {t.task_id}  ·  {t.gpu or '—'}  ·  {tr(LABELS[t.state], t.state)}")
            if t.state == "ready":
                when = datetime.fromtimestamp(t.claim_by).astimezone().strftime("%H:%M:%S %Z")
                print(
                    tr(
                        f"  请在 {when} 前接手。接手后须自行结束实例。",
                        f"  Claim by {when}. End claimed runtimes manually.",
                    )
                )
            if t.state == "watching":
                print(
                    tr("  只检查已分配的显卡，不创建或释放实例。", "  Read-only. No allocation or release.")
                )
            if t.external_ref:
                print(
                    tr(
                        "  外部实例，请在原客户端管理。",
                        "  Manage this external runtime in its original client.",
                    )
                )
            elif t.state in ("claimed", "connected") and not sim:
                print(
                    tr(
                        "  自动释放已取消。请用原实例，结束时手动释放。",
                        "  Auto-release is off. Use and end the original runtime.",
                    )
                )
            if t.state in ("review", "protected", "checking", "deleting") and not sim:
                print(
                    tr(
                        "  可能还在计费。请在 Colab 核实使用状态。",
                        "  Check the runtime in Colab. Charges may continue.",
                    )
                )
        else:
            print(tr("  还没有任务。默认只等 A100。", "  No task yet. Default target: A100."))
        flags = ["--simulate"] if sim else []
        choices = {
            "1": tr("演示四种结果", "Four quick examples")
            if sim
            else tr("查看账号资格", "Check eligibility"),
            "2": tr("启动模拟等待", "Start a simulation") if sim else tr("真实申请", "Request a real GPU"),
            "3": tr("查看详情", "Task details"),
            "4": tr("接手", "Claim"),
            "5": tr("取消等待或放弃", "Cancel or decline"),
            "6": tr("推进模拟时间", "Advance clock") if sim else tr("接手后检查原实例", "Verify handoff"),
            "7": tr("结束当前模拟", "End simulation") if sim else tr("管理后台服务", "Manage worker"),
        }
        if not sim:
            choices["8"] = tr("登录或退出 Google", "Google login or logout")
            choices["9"] = tr("测试 Mac 通知", "Test Mac notification")
        if t and (t.kind == "watch" or t.external_ref):
            choices.pop("4")
            if t.state != "watching":
                choices.pop("5")
        choices["D"] = tr("查看已有显卡（只读）", "Discover assigned GPUs (read only)")
        choices["W"] = tr("监看已有显卡（不申请）", "Watch assignments without requesting a GPU")
        if not sim:
            choices.pop("6")
        if t and t.state in ("found", "claimed", "connected"):
            choices["H"] = tr("核对原实例，显示私有标识", "Verify handoff and show private ID")
        choices["S"] = tr(
            "用 Google 登录并查看显卡资格（只读）", "Sign in with Google and check GPUs (read only)"
        )
        for k, v in choices.items():
            print(f"   {k}  {v}")
        switch = tr("切换到 Google", "Switch to Google") if sim else tr("回到模拟", "Back to simulation")
        print(f"   G  {switch}     L  {tr('English', '中文')}     Q  {tr('退出', 'Quit')}")
        key = input("\n  › ").lower().strip()
        if key in ("q", "quit", "exit"):
            return 0
        if key.upper() not in choices and key not in ("l", "g", "6"):
            continue
        if key == "l":
            chinese = not chinese
        elif key == "s":
            if run(["login"]) == 0:
                sim = False
                run(["account"])
        elif key == "g":
            sim = not sim
        elif key == "d":
            run(["discover", *flags])
        elif key == "w":
            print(
                tr(
                    "  每 5 分钟只读检查一次，最多 5 小时。只监看账号已有实例，不申请、不释放。",
                    "  Read-only checks every 5 minutes for up to 5 hours. No allocation or release.",
                )
            )
            gpu = input(tr("  目标型号 [A100]  ", "  GPU targets [A100]  ")).strip() or "A100"
            run(["watch", "--gpu", gpu, *(["--simulate", "--scenario", "appears"] if sim else [])])
        elif key == "h" and t and t.state in ("found", "claimed", "connected"):
            run(["handoff", t.task_id, *flags])
        elif key == "1":
            run(["demo"] if sim else ["account"])
        elif key == "2":
            gpu = (
                input(
                    tr(
                        "  型号按优先顺序填写，逗号分隔 [A100]  ",
                        "  Ordered GPUs, comma-separated [A100]  ",
                    )
                ).strip()
                or "A100"
            )
            if sim:
                print(
                    tr(
                        "  1 分配成功   2 A100 缺卡   3 检测到活动   4 活动未知",
                        "  1 Ready   2 No A100   3 In use   4 Activity unknown",
                    )
                )
                name = {"1": "ready", "2": "fallback", "3": "in-use", "4": "unknown"}.get(
                    input("  [1]  ").strip() or "1"
                )
                if name:
                    run(["wait", "--simulate", "--gpu", gpu, "--scenario", name])
            else:
                print(
                    tr(
                        "  可能消耗 CU。先接手再连接。无人接手时将检查并释放，离线或无法核实时可能继续计费。",
                        "  CU may be charged. Claim before connecting. Offline or unknown activity may delay release.",
                    )
                )
                run(["wait", "--gpu", gpu, "--live"])
        elif key in ("3", "4", "5", "6", "7") and not t and (key != "7" or sim):
            print(tr("  暂无任务。", "  No task in this mode."))
        elif key == "3":
            run(["status", t.task_id, *flags])
        elif key == "4":
            run(["claim", t.task_id, *flags])
        elif key == "5":
            action = "cancel" if t.state in ("watching", "waiting", "creating") else "release"
            if (
                sim
                or input(
                    tr("  确认取消或放弃当前任务？[y/N] ", "  Cancel or decline this task? [y/N] ")
                ).lower()
                == "y"
            ):
                run([action, t.task_id, *flags])
        elif key == "6":
            if sim:
                step = "300" if t.kind == "watch" else "600"
                seconds = (
                    input(tr(f"  推进秒数 [{step}]  ", f"  Advance seconds [{step}]  ")).strip() or step
                )
                run(["advance", seconds, *flags])
            else:
                run(["handoff", t.task_id])
        elif key == "7":
            if sim:
                run(["reset-demo", "--simulate"])
            else:
                run(["agent", "status"])
                action = input(
                    tr(
                        "  1 安装后台服务   2 卸载   回车返回  ",
                        "  1 Install   2 Uninstall   Enter returns  ",
                    )
                ).strip()
                if action in ("1", "2"):
                    run(["agent", "install" if action == "1" else "uninstall"])
        elif not sim and key == "8":
            action = input(
                tr(
                    "  1 只读   2 管理运行时（含删除权限）   3 本机退出   回车返回  ",
                    "  1 Read only   2 Manage (includes delete)   3 Local logout   Enter returns  ",
                )
            ).strip()
            if action == "3":
                run(["logout"])
            if action in ("1", "2"):
                if default_client().exists():
                    run(["login", "--manage"] if action == "2" else ["login"])
                    continue
                raw = input(
                    tr(
                        "  拖入 OAuth 桌面客户端 JSON 文件，回车确认  ",
                        "  Drag in a Desktop OAuth JSON file and press Enter  ",
                    )
                ).strip()
                try:
                    paths = shlex.split(raw)
                except ValueError:
                    paths = []
                if len(paths) == 1:
                    args = ["login", "--client", paths[0]]
                    run(args + (["--manage"] if action == "2" else []))
        elif not sim and key == "9":
            run(["notify-test"])
