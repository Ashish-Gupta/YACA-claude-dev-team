#!/usr/bin/env python3
"""
Sprint Manager CLI — used by agents via Bash to manage sprints.

Usage:
  python tools/sprint_manager.py status
  python tools/sprint_manager.py start --goal "Ship auth feature" --duration 14
  python tools/sprint_manager.py end
  python tools/sprint_manager.py standup
  python tools/sprint_manager.py report
  python tools/sprint_manager.py log "Completed login API implementation"
"""

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

BACKLOG_FILE = Path("data/backlog.json")
SPRINTS_DIR = Path("data/sprints")
REPORTS_DIR = Path("data/reports")


def load_backlog() -> dict:
    if not BACKLOG_FILE.exists():
        return {"project_name": "Project", "stories": [], "current_sprint": 0}
    return json.loads(BACKLOG_FILE.read_text())


def save_backlog(backlog: dict) -> None:
    backlog["updated_at"] = datetime.now().isoformat()
    BACKLOG_FILE.write_text(json.dumps(backlog, indent=2))


def sprint_file(number: int) -> Path:
    return SPRINTS_DIR / f"sprint_{number}.json"


def load_sprint(number: int) -> dict | None:
    path = sprint_file(number)
    if not path.exists():
        return None
    return json.loads(path.read_text())


def save_sprint(sprint: dict) -> None:
    SPRINTS_DIR.mkdir(parents=True, exist_ok=True)
    sprint["updated_at"] = datetime.now().isoformat()
    sprint_file(sprint["number"]).write_text(json.dumps(sprint, indent=2))


def current_sprint_number() -> int:
    return load_backlog().get("current_sprint", 0)


def cmd_status(args):
    backlog = load_backlog()
    sprint_num = backlog.get("current_sprint", 0)

    if sprint_num == 0:
        print("No active sprint. Run: python tools/sprint_manager.py start")
        return

    sprint = load_sprint(sprint_num)
    if not sprint:
        print(f"Sprint {sprint_num} data not found.")
        return

    stories = [s for s in backlog["stories"] if s.get("sprint") == sprint_num]
    total_points = sum(s.get("story_points", 0) for s in stories)
    done_points = sum(s.get("story_points", 0) for s in stories if s.get("status") == "done")
    in_progress = [s for s in stories if s.get("status") == "in_progress"]
    blocked = [s for s in stories if s.get("status") == "blocked"]

    start = datetime.fromisoformat(sprint["start_date"])
    end = datetime.fromisoformat(sprint["end_date"])
    today = datetime.now()
    days_left = (end - today).days

    print(f"\n{'='*55}")
    print(f"  Sprint {sprint_num}: {sprint.get('goal', 'No goal set')}")
    print(f"{'='*55}")
    print(f"  Period : {sprint['start_date'][:10]} → {sprint['end_date'][:10]}")
    print(f"  Status : {sprint.get('status', 'active').upper()}")
    print(f"  Days   : {max(0, days_left)} remaining")
    print(f"\n  Progress: {done_points}/{total_points} points ({int(done_points/total_points*100) if total_points else 0}%)")

    status_counts = {}
    for s in stories:
        st = s.get("status", "todo")
        status_counts[st] = status_counts.get(st, 0) + 1

    print(f"\n  Stories by status:")
    for status, count in sorted(status_counts.items()):
        print(f"    {status:<12} {count}")

    if in_progress:
        print(f"\n  🔄 In Progress:")
        for s in in_progress:
            print(f"    [{s['id'][:7]}] {s['title']}")

    if blocked:
        print(f"\n  🚫 Blocked:")
        for s in blocked:
            print(f"    [{s['id'][:7]}] {s['title']}")

    if sprint.get("log"):
        print(f"\n  📝 Recent Log:")
        for entry in sprint["log"][-5:]:
            print(f"    {entry['timestamp'][:16]} — {entry['message']}")

    print()


def cmd_start(args):
    backlog = load_backlog()
    current = backlog.get("current_sprint", 0)
    new_num = current + 1

    # Check if there's an active sprint
    if current > 0:
        existing = load_sprint(current)
        if existing and existing.get("status") == "active":
            print(f"❌ Sprint {current} is still active. End it first.", file=sys.stderr)
            sys.exit(1)

    start = datetime.now()
    end = start + timedelta(days=args.duration)

    sprint = {
        "number": new_num,
        "goal": args.goal,
        "status": "active",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "duration_days": args.duration,
        "log": [],
        "retrospective": None,
    }

    save_sprint(sprint)
    backlog["current_sprint"] = new_num
    save_backlog(backlog)

    stories = [s for s in backlog["stories"] if s.get("sprint") == new_num]
    total_points = sum(s.get("story_points", 0) for s in stories)

    print(f"\n🚀 Sprint {new_num} started!")
    print(f"  Goal    : {args.goal}")
    print(f"  Period  : {start.date()} → {end.date()} ({args.duration} days)")
    print(f"  Stories : {len(stories)} ({total_points} points)")
    if not stories:
        print("\n  ⚠️  No stories assigned. Use: python tools/backlog_manager.py move-to-sprint <id> {new_num}")


def cmd_end(args):
    backlog = load_backlog()
    sprint_num = backlog.get("current_sprint", 0)

    if sprint_num == 0:
        print("❌ No active sprint.", file=sys.stderr)
        sys.exit(1)

    sprint = load_sprint(sprint_num)
    if not sprint:
        print(f"❌ Sprint {sprint_num} data not found.", file=sys.stderr)
        sys.exit(1)

    stories = [s for s in backlog["stories"] if s.get("sprint") == sprint_num]
    total_points = sum(s.get("story_points", 0) for s in stories)
    done_points = sum(s.get("story_points", 0) for s in stories if s.get("status") == "done")
    incomplete = [s for s in stories if s.get("status") != "done"]

    sprint["status"] = "completed"
    sprint["actual_end_date"] = datetime.now().isoformat()
    sprint["velocity"] = done_points
    sprint["completion_rate"] = round(done_points / total_points * 100, 1) if total_points else 0
    save_sprint(sprint)

    # Generate report
    report = {
        "sprint": sprint_num,
        "goal": sprint.get("goal"),
        "completed_at": datetime.now().isoformat(),
        "velocity": done_points,
        "planned_points": total_points,
        "completion_rate": sprint["completion_rate"],
        "completed_stories": [s for s in stories if s.get("status") == "done"],
        "incomplete_stories": incomplete,
    }

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS_DIR / f"sprint_{sprint_num}_report.json"
    report_path.write_text(json.dumps(report, indent=2))

    print(f"\n✅ Sprint {sprint_num} ended!")
    print(f"  Velocity    : {done_points}/{total_points} points ({sprint['completion_rate']}%)")
    print(f"  Incomplete  : {len(incomplete)} stories")
    print(f"  Report saved: {report_path}")

    if incomplete:
        print(f"\n  ⚠️  Incomplete stories (carry over to next sprint):")
        for s in incomplete:
            print(f"    [{s['id'][:7]}] {s['title']} ({s.get('status', 'todo')})")


def cmd_standup(args):
    backlog = load_backlog()
    sprint_num = backlog.get("current_sprint", 0)

    if sprint_num == 0:
        print("No active sprint.")
        return

    sprint = load_sprint(sprint_num)
    stories = [s for s in backlog["stories"] if s.get("sprint") == sprint_num]

    done_today = [s for s in stories if s.get("status") == "done"]
    in_progress = [s for s in stories if s.get("status") == "in_progress"]
    todo = [s for s in stories if s.get("status") == "todo"]
    blocked = [s for s in stories if s.get("status") == "blocked"]

    print(f"\n📅 Daily Standup — Sprint {sprint_num}")
    print(f"   Goal: {sprint.get('goal', 'N/A')}\n")

    print("✅ Done:")
    for s in done_today:
        print(f"  • {s['title']}")
    if not done_today:
        print("  (none)")

    print("\n🔄 In Progress:")
    for s in in_progress:
        print(f"  • {s['title']}")
    if not in_progress:
        print("  (none)")

    print("\n📋 Todo:")
    for s in todo[:5]:
        print(f"  • {s['title']}")
    if len(todo) > 5:
        print(f"  ... and {len(todo) - 5} more")

    if blocked:
        print("\n🚫 Blockers:")
        for s in blocked:
            print(f"  • {s['title']}")


def cmd_log(args):
    backlog = load_backlog()
    sprint_num = backlog.get("current_sprint", 0)

    if sprint_num == 0:
        print("❌ No active sprint.", file=sys.stderr)
        sys.exit(1)

    sprint = load_sprint(sprint_num)
    if not sprint:
        print(f"❌ Sprint {sprint_num} not found.", file=sys.stderr)
        sys.exit(1)

    if "log" not in sprint:
        sprint["log"] = []

    sprint["log"].append({
        "timestamp": datetime.now().isoformat(),
        "message": args.message,
    })
    save_sprint(sprint)
    print(f"📝 Logged: {args.message}")


def cmd_report(args):
    backlog = load_backlog()
    sprint_num = args.sprint or backlog.get("current_sprint", 0)

    report_path = REPORTS_DIR / f"sprint_{sprint_num}_report.json"
    if report_path.exists():
        report = json.loads(report_path.read_text())
        print(json.dumps(report, indent=2))
    else:
        # Show current sprint status as interim report
        cmd_status(args)


def main():
    parser = argparse.ArgumentParser(description="Sprint Manager")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("status", help="Show sprint status")

    p_start = subparsers.add_parser("start", help="Start a new sprint")
    p_start.add_argument("--goal", "-g", required=True, help="Sprint goal")
    p_start.add_argument("--duration", "-d", type=int, default=14, help="Duration in days")

    subparsers.add_parser("end", help="End the current sprint")
    subparsers.add_parser("standup", help="Daily standup summary")

    p_log = subparsers.add_parser("log", help="Log a sprint event")
    p_log.add_argument("message", help="Log message")

    p_report = subparsers.add_parser("report", help="Show sprint report")
    p_report.add_argument("--sprint", type=int, help="Sprint number (default: current)")

    args = parser.parse_args()

    {
        "status": cmd_status,
        "start": cmd_start,
        "end": cmd_end,
        "standup": cmd_standup,
        "log": cmd_log,
        "report": cmd_report,
    }[args.command](args)


if __name__ == "__main__":
    main()
