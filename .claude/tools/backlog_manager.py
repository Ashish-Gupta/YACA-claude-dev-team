#!/usr/bin/env python3
"""
Backlog Manager CLI — used by agents via Bash to manage the product backlog.

Usage:
  python tools/backlog_manager.py list
  python tools/backlog_manager.py add "story title" --priority high --points 5
  python tools/backlog_manager.py update <id> --status in_progress
  python tools/backlog_manager.py show <id>
  python tools/backlog_manager.py remove <id>
  python tools/backlog_manager.py move-to-sprint <id> <sprint_number>
"""

import argparse
import json
import sys
import uuid
from datetime import datetime
from pathlib import Path

BACKLOG_FILE = Path("data/backlog.json")


def load_backlog() -> dict:
    if not BACKLOG_FILE.exists():
        return {
            "project_name": "Project",
            "created_at": datetime.now().isoformat(),
            "stories": [],
            "current_sprint": 0,
        }
    return json.loads(BACKLOG_FILE.read_text())


def save_backlog(backlog: dict) -> None:
    BACKLOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    backlog["updated_at"] = datetime.now().isoformat()
    BACKLOG_FILE.write_text(json.dumps(backlog, indent=2))


def cmd_list(args):
    backlog = load_backlog()
    stories = backlog["stories"]

    if args.sprint is not None:
        stories = [s for s in stories if s.get("sprint") == args.sprint]
    if args.status:
        stories = [s for s in stories if s.get("status") == args.status]

    if not stories:
        print("No stories found.")
        return

    status_icon = {
        "todo": "📋",
        "in_progress": "🔄",
        "in_review": "👀",
        "done": "✅",
        "blocked": "🚫",
    }

    priority_icon = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🟢"}

    print(f"\n{'ID':<8} {'P':<2} {'Pts':<4} {'Status':<12} {'Sprint':<7} Title")
    print("-" * 70)
    for s in stories:
        p_icon = priority_icon.get(s.get("priority", "medium"), "⚪")
        s_icon = status_icon.get(s.get("status", "todo"), "❓")
        sprint = str(s.get("sprint", "-"))
        points = str(s.get("story_points", "?"))
        print(
            f"{s['id'][:7]:<8} {p_icon:<2} {points:<4} {s_icon} {s.get('status','todo'):<10} {sprint:<7} {s['title']}"
        )
    print(f"\nTotal: {len(stories)} stories")


def cmd_add(args):
    backlog = load_backlog()
    story = {
        "id": str(uuid.uuid4()),
        "title": args.title,
        "description": args.description or "",
        "priority": args.priority,
        "story_points": args.points,
        "status": "todo",
        "sprint": None,
        "assignee": None,
        "created_at": datetime.now().isoformat(),
        "acceptance_criteria": [],
        "tasks": [],
    }
    backlog["stories"].append(story)
    save_backlog(backlog)
    print(f"✅ Story added: {story['id'][:8]} — {story['title']}")
    return story["id"]


def cmd_update(args):
    backlog = load_backlog()
    story = next((s for s in backlog["stories"] if s["id"].startswith(args.id)), None)
    if not story:
        print(f"❌ Story not found: {args.id}", file=sys.stderr)
        sys.exit(1)

    if args.status:
        story["status"] = args.status
    if args.priority:
        story["priority"] = args.priority
    if args.points is not None:
        story["story_points"] = args.points
    if args.assignee:
        story["assignee"] = args.assignee
    if args.description:
        story["description"] = args.description

    story["updated_at"] = datetime.now().isoformat()
    save_backlog(backlog)
    print(f"✅ Story updated: {story['id'][:8]} — {story['title']}")


def cmd_show(args):
    backlog = load_backlog()
    story = next((s for s in backlog["stories"] if s["id"].startswith(args.id)), None)
    if not story:
        print(f"❌ Story not found: {args.id}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(story, indent=2))


def cmd_remove(args):
    backlog = load_backlog()
    before = len(backlog["stories"])
    backlog["stories"] = [s for s in backlog["stories"] if not s["id"].startswith(args.id)]
    if len(backlog["stories"]) == before:
        print(f"❌ Story not found: {args.id}", file=sys.stderr)
        sys.exit(1)
    save_backlog(backlog)
    print(f"🗑️  Story removed: {args.id}")


def cmd_move_to_sprint(args):
    backlog = load_backlog()
    story = next((s for s in backlog["stories"] if s["id"].startswith(args.id)), None)
    if not story:
        print(f"❌ Story not found: {args.id}", file=sys.stderr)
        sys.exit(1)
    story["sprint"] = args.sprint
    story["updated_at"] = datetime.now().isoformat()
    save_backlog(backlog)
    print(f"✅ Story {args.id[:8]} moved to Sprint {args.sprint}")


def cmd_set_project(args):
    backlog = load_backlog()
    backlog["project_name"] = args.name
    save_backlog(backlog)
    print(f"✅ Project name set to: {args.name}")


def main():
    parser = argparse.ArgumentParser(description="Backlog Manager")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # list
    p_list = subparsers.add_parser("list", help="List stories")
    p_list.add_argument("--sprint", type=int, help="Filter by sprint number")
    p_list.add_argument("--status", help="Filter by status")

    # add
    p_add = subparsers.add_parser("add", help="Add a story")
    p_add.add_argument("title", help="Story title")
    p_add.add_argument("--description", "-d", help="Story description")
    p_add.add_argument(
        "--priority", "-p", choices=["critical", "high", "medium", "low"], default="medium"
    )
    p_add.add_argument("--points", type=int, default=3, help="Story points")

    # update
    p_update = subparsers.add_parser("update", help="Update a story")
    p_update.add_argument("id", help="Story ID (prefix)")
    p_update.add_argument("--status", choices=["todo", "in_progress", "in_review", "done", "blocked"])
    p_update.add_argument("--priority", choices=["critical", "high", "medium", "low"])
    p_update.add_argument("--points", type=int)
    p_update.add_argument("--assignee")
    p_update.add_argument("--description")

    # show
    p_show = subparsers.add_parser("show", help="Show story details")
    p_show.add_argument("id", help="Story ID (prefix)")

    # remove
    p_remove = subparsers.add_parser("remove", help="Remove a story")
    p_remove.add_argument("id", help="Story ID (prefix)")

    # move-to-sprint
    p_mts = subparsers.add_parser("move-to-sprint", help="Move story to sprint")
    p_mts.add_argument("id", help="Story ID (prefix)")
    p_mts.add_argument("sprint", type=int, help="Sprint number")

    # set-project
    p_sp = subparsers.add_parser("set-project", help="Set project name")
    p_sp.add_argument("name", help="Project name")

    args = parser.parse_args()

    commands = {
        "list": cmd_list,
        "add": cmd_add,
        "update": cmd_update,
        "show": cmd_show,
        "remove": cmd_remove,
        "move-to-sprint": cmd_move_to_sprint,
        "set-project": cmd_set_project,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
