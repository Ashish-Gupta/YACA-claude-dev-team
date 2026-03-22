#!/usr/bin/env python3

from __future__ import annotations

import argparse
import curses
import curses.ascii
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
# Check for a shared DB in the project root's config folder, otherwise use local
ROOT_DIR = SCRIPT_DIR.parent.parent
SHARED_DB_PATH = ROOT_DIR / ".ai-team-config" / "stories.db"

if SHARED_DB_PATH.exists():
    DEFAULT_DB_PATH = SHARED_DB_PATH
else:
    DEFAULT_DB_PATH = SCRIPT_DIR / "stories.db"

DEFAULT_JSON_PATH = SCRIPT_DIR / "stories.json"
DEFAULT_STATUSES = ("draft", "pending", "in_progress", "blocked", "closed")
DEFAULT_PHASES = ("product", "design", "implementation", "review", "test", "deployment", "approval", "closed")
LIST_HEADER_HEIGHT = 1
DETAIL_HEADER_HEIGHT = 1
STATUS_COLUMN_WIDTH = 11
PHASE_COLUMN_WIDTH = 14

COLOR_DEFAULT = 1
COLOR_HEADING = 2
COLOR_FOOTER = 3
COLOR_ACTIVE_ROW = 4
COLOR_ACTIVE_PANE = 5
COLOR_ERROR = 6
COLOR_TABLE_HEADER = 7
COLOR_STATUS_DRAFT = 8
COLOR_STATUS_PENDING = 9
COLOR_STATUS_IN_PROGRESS = 10
COLOR_STATUS_BLOCKED = 11
COLOR_STATUS_CLOSED = 12

REQUIRED_STORY_FIELDS = (
    "id",
    "title",
    "description",
    "acceptanceCriteria",
    "references",
    "status",
    "currentPhase",
    "updates",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Manage .github/ai-team stories stored in SQLite."
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Path to the SQLite database file.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    migrate_parser = subparsers.add_parser(
        "migrate", help="Upsert stories from stories.json into SQLite."
    )
    migrate_parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_JSON_PATH,
        help="Path to the legacy JSON story file.",
    )

    status_parser = subparsers.add_parser(
        "status", help="Show all story statuses or one specific story status."
    )
    status_parser.add_argument(
        "story_id",
        nargs="?",
        help="Optional story id to inspect.",
    )
    status_parser.add_argument(
        "--format",
        choices=("table", "json"),
        default="table",
        help="Output format for the status command.",
    )

    show_parser = subparsers.add_parser(
        "show", help="Show a full story record as formatted JSON."
    )
    show_parser.add_argument("story_id", help="Story id to print.")

    search_parser = subparsers.add_parser(
        "search", help="Search stories by story id using partial or exact matching."
    )
    search_parser.add_argument("query", help="Full or partial story id to match.")
    search_parser.add_argument(
        "--format",
        choices=("table", "json"),
        default="table",
        help="Output format for the search command.",
    )

    upsert_parser = subparsers.add_parser(
        "upsert", help="Insert or replace one story from a JSON file or stdin."
    )
    upsert_parser.add_argument(
        "input_path",
        help="Path to a JSON file containing one story object, or '-' for stdin.",
    )

    delete_parser = subparsers.add_parser(
        "delete", help="Permanently delete a story from SQLite."
    )
    delete_parser.add_argument("story_id", help="Story id to delete.")

    subparsers.add_parser(
        "tui",
        help="Launch an interactive curses TUI for browsing and editing stories.",
    ).add_argument(
        "--refresh",
        type=int,
        default=0,
        help="Optional auto-refresh interval in seconds while the TUI is open.",
    )

    return parser.parse_args()


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    initialize_schema(connection)
    return connection


def initialize_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS documents (
            key TEXT PRIMARY KEY,
            json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS stories (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            current_phase TEXT NOT NULL,
            effort_level INTEGER DEFAULT 5,
            checkpoint_owner TEXT,
            checkpoint_updated_at TEXT,
            checkpoint_summary TEXT,
            story_json TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_stories_status ON stories(status);
        CREATE INDEX IF NOT EXISTS idx_stories_current_phase ON stories(current_phase);
        CREATE INDEX IF NOT EXISTS idx_stories_checkpoint_updated_at
            ON stories(checkpoint_updated_at);
        """
    )
    # Automatic Migration for effort_level and checkpoint_summary if they don't exist
    cursor = connection.execute("PRAGMA table_info(stories)")
    columns = [row["name"] for row in cursor.fetchall()]
    if "effort_level" not in columns:
        connection.execute("ALTER TABLE stories ADD COLUMN effort_level INTEGER DEFAULT 5")
    if "checkpoint_summary" not in columns:
        connection.execute("ALTER TABLE stories ADD COLUMN checkpoint_summary TEXT")
    
    connection.commit()


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=True, separators=(",", ":"))


def validate_story(story: dict[str, Any]) -> None:
    missing = [field for field in REQUIRED_STORY_FIELDS if field not in story]
    if missing:
        raise ValueError(f"Story is missing required fields: {', '.join(missing)}")


def upsert_story(connection: sqlite3.Connection, story: dict[str, Any]) -> None:
    validate_story(story)
    checkpoint = story.get("checkpoint") or {}
    connection.execute(
        """
        INSERT INTO stories (
            id,
            title,
            status,
            current_phase,
            effort_level,
            checkpoint_owner,
            checkpoint_updated_at,
            checkpoint_summary,
            story_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            status = excluded.status,
            current_phase = excluded.current_phase,
            effort_level = excluded.effort_level,
            checkpoint_owner = excluded.checkpoint_owner,
            checkpoint_updated_at = excluded.checkpoint_updated_at,
            checkpoint_summary = excluded.checkpoint_summary,
            story_json = excluded.story_json
        """,
        (
            story["id"],
            story["title"],
            story["status"],
            story["currentPhase"],
            story.get("effortLevel", 5),
            checkpoint.get("owner"),
            checkpoint.get("updatedAt"),
            checkpoint.get("summary"),
            dump_json(story),
        ),
    )


def fetch_story(connection: sqlite3.Connection, story_id: str) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT id, title, status, current_phase, effort_level, checkpoint_owner, checkpoint_updated_at, checkpoint_summary, story_json
        FROM stories
        WHERE id = ?
        """,
        (story_id,),
    ).fetchone()


def fetch_story_payload(
    connection: sqlite3.Connection, story_id: str
) -> dict[str, Any] | None:
    row = fetch_story(connection, story_id)
    if row is None:
        return None
    return json.loads(row["story_json"])

def fetch_story_summaries(
    connection: sqlite3.Connection, story_id_query: str | None = None
) -> list[dict[str, str]]:
    rows = connection.execute(
        """
        SELECT id, title, status, current_phase, effort_level, checkpoint_owner, checkpoint_updated_at
        FROM stories
        ORDER BY
            CASE status
                WHEN 'in_progress' THEN 0
                WHEN 'pending' THEN 1
                WHEN 'blocked' THEN 2
                WHEN 'closed' THEN 3
                ELSE 4
            END,
            COALESCE(checkpoint_updated_at, ''),
            id
        """
    ).fetchall()
    payload = [dict(row) for row in rows]
    if story_id_query:
        query = story_id_query.lower()
        payload = [row for row in payload if query in row["id"].lower()]
    return payload


def fetch_workflow_phases(connection: sqlite3.Connection) -> tuple[str, ...]:
    row = connection.execute(
        "SELECT json FROM documents WHERE key = 'workflow'"
    ).fetchone()
    if row is None:
        return DEFAULT_PHASES

    payload = json.loads(row["json"])
    phases = payload.get("phases")
    if isinstance(phases, list) and all(isinstance(item, str) for item in phases):
        return tuple(phases)
    return DEFAULT_PHASES


def save_story(connection: sqlite3.Connection, story: dict[str, Any]) -> None:
    upsert_story(connection, story)
    connection.commit()


def migrate(connection: sqlite3.Connection, source_path: Path) -> None:
    payload = load_json(source_path)
    for document_key in ("meta", "workflow", "storyTemplate"):
        if document_key in payload:
            connection.execute(
                """
                INSERT INTO documents (key, json)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET json = excluded.json
                """,
                (document_key, dump_json(payload[document_key])),
            )

    for story in payload.get("stories", []):
        upsert_story(connection, story)

    connection.commit()
    print(
        f"Migrated {len(payload.get('stories', []))} stories from {source_path} to SQLite."
    )


def render_table(rows: list[dict[str, str]]) -> str:
    headers = ("id", "status", "current_phase", "effort_level", "title")
    widths: dict[str, int] = {}
    for header in headers:
        candidate_widths = [len(header), *(len(str(row.get(header, ""))) for row in rows)]
        widths[header] = max(candidate_widths)
    lines = [
        "  ".join(header.ljust(widths[header]) for header in headers),
        "  ".join("-" * widths[header] for header in headers),
    ]
    for row in rows:
        lines.append(
            "  ".join(str(row.get(header, "")).ljust(widths[header]) for header in headers)
        )
    return "\n".join(lines)


def command_status(
    connection: sqlite3.Connection, story_id: str | None, output_format: str
) -> int:
    if story_id:
        row = fetch_story(connection, story_id)
        if row is None:
            print(f"Story '{story_id}' was not found.", file=sys.stderr)
            return 1
        payload = {
            "id": row["id"],
            "status": row["status"],
            "current_phase": row["current_phase"],
            "effort_level": row["effort_level"],
            "title": row["title"],
            "checkpoint_owner": row["checkpoint_owner"] or "",
            "checkpoint_updated_at": row["checkpoint_updated_at"] or "",
            "checkpoint_summary": row["checkpoint_summary"] or "",
        }
        if output_format == "json":
            print(json.dumps(payload, indent=2))
        else:
            print(render_table([payload]))
        return 0

    payload = fetch_story_summaries(connection)
    if output_format == "json":
        print(json.dumps(payload, indent=2))
    else:
        print(render_table(payload))
    return 0


def command_search(
    connection: sqlite3.Connection, query: str, output_format: str
) -> int:
    payload = fetch_story_summaries(connection, query)
    if output_format == "json":
        print(json.dumps(payload, indent=2))
        return 0
    if not payload:
        print(f"No stories matched '{query}'.")
        return 0
    print(render_table(payload))
    return 0


def command_show(connection: sqlite3.Connection, story_id: str) -> int:
    story = fetch_story_payload(connection, story_id)
    if story is None:
        print(f"Story '{story_id}' was not found.", file=sys.stderr)
        return 1
    print(json.dumps(story, indent=2))
    return 0


def read_story_input(input_path: str) -> dict[str, Any]:
    if input_path == "-":
        payload = json.load(sys.stdin)
    else:
        with Path(input_path).open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("Upsert input must be a single story JSON object.")
    return payload


def command_upsert(connection: sqlite3.Connection, input_path: str) -> int:
    story = read_story_input(input_path)
    save_story(connection, story)
    print(f"Upserted story '{story['id']}'.")
    return 0


def delete_story(connection: sqlite3.Connection, story_id: str) -> bool:
    cursor = connection.execute("DELETE FROM stories WHERE id = ?", (story_id,))
    connection.commit()
    return cursor.rowcount > 0


def command_delete(connection: sqlite3.Connection, story_id: str) -> int:
    if delete_story(connection, story_id):
        print(f"Successfully deleted story '{story_id}'.")
        return 0
    else:
        print(f"Error: Story '{story_id}' not found.", file=sys.stderr)
        return 1


def wrap_paragraph(
    text: str,
    width: int,
    initial_indent: str = "",
    subsequent_indent: str = "",
) -> list[str]:
    clean = (text if text else "").replace("\r\n", "\n").replace("\r", "\n").replace(
        "\t", "    "
    )
    wrapped_lines: list[str] = []
    for raw_line in clean.split("\n"):
        if raw_line == "":
            wrapped_lines.append(initial_indent.rstrip())
            continue
        wrapped = textwrap.wrap(
            raw_line,
            width=max(width, 10),
            initial_indent=initial_indent,
            subsequent_indent=subsequent_indent,
            replace_whitespace=False,
            drop_whitespace=False,
        )
        wrapped_lines.extend(wrapped or [f"{initial_indent}{raw_line}"])
    return wrapped_lines or [initial_indent.rstrip()]


def clip_text(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text.ljust(width)
    if width <= 3:
        return "." * width
    return f"{text[: width - 3]}...".ljust(width)


def clip_middle(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text.ljust(width)
    if width <= 3:
        return "." * width
    left = max((width - 3) // 2, 1)
    right = max(width - 3 - left, 1)
    return f"{text[:left]}...{text[-right:]}".ljust(width)


def format_story_cell(story: dict[str, str], width: int) -> str:
    story_id = story.get("id", "")
    title = story.get("title", "")
    if width <= 0:
        return ""
    if width < 18:
        return clip_middle(story_id, width)

    separator = " | "
    available = width - len(separator)
    if available <= 0:
        return clip_middle(story_id, width)

    min_id_width = min(12, available)
    min_title_width = min(8, max(available - min_id_width, 0))
    id_width = min(max(available // 2, min_id_width), max(available - min_title_width, min_id_width))
    title_width = max(available - id_width, 0)

    if title_width == 0:
        return clip_middle(story_id, width)

    short_title_width = min(len(title), title_width)
    if short_title_width < title_width:
        id_width = min(available - short_title_width, max(id_width, min_id_width))
        title_width = available - id_width

    if title_width < min_title_width and available > min_id_width:
        title_width = min_title_width
        id_width = max(available - title_width, min_id_width)
        title_width = max(available - id_width, 0)

    if title_width <= 0:
        return clip_middle(story_id, width)

    id_cell = clip_middle(story_id, id_width)
    title_cell = clip_text(title, title_width)
    return f"{id_cell}{separator}{title_cell}".ljust(width)


def format_list_header(width: int) -> str:
    story_width = max(width - STATUS_COLUMN_WIDTH - PHASE_COLUMN_WIDTH - 2, 0)
    return (
        f"{'STATUS':<{STATUS_COLUMN_WIDTH}} "
        f"{'PHASE':<{PHASE_COLUMN_WIDTH}} "
        f"{clip_text('STORY', story_width)}"
    )


def format_list_row(story: dict[str, str], width: int) -> str:
    story_width = max(width - STATUS_COLUMN_WIDTH - PHASE_COLUMN_WIDTH - 2, 0)
    status_cell = clip_text(story.get("status", ""), STATUS_COLUMN_WIDTH)
    phase_cell = clip_text(story.get("current_phase", ""), PHASE_COLUMN_WIDTH)
    story_cell = format_story_cell(story, story_width)
    return f"{status_cell} {phase_cell} {story_cell}".ljust(width)


def build_story_detail_lines(story: dict[str, Any], width: int) -> list[str]:
    lines: list[str] = []
    checkpoint = story.get("checkpoint") or {}
    approval = story.get("approval") or {}

    lines.extend(wrap_paragraph(f"ID: {story.get('id', '')}", width))
    lines.extend(wrap_paragraph(f"Title: {story.get('title', '')}", width))
    lines.extend(
        wrap_paragraph(
            f"Status: {story.get('status', '')} | Phase: {story.get('currentPhase', '')} | Effort: {story.get('effortLevel', 5)}",
            width,
        )
    )
    lines.extend(
        wrap_paragraph(
            "Checkpoint: "
            f"{checkpoint.get('owner', '')} @ {checkpoint.get('updatedAt', '')}",
            width,
        )
    )
    if checkpoint.get("summary"):
        lines.extend(wrap_paragraph(f"Summary: {checkpoint.get('summary')}", width, initial_indent="  "))
    lines.extend(
        wrap_paragraph(
            f"Approved: {approval.get('approvedByUser', False)} | Feedback: {approval.get('feedback', '')}",
            width,
        )
    )
    lines.append("")
    lines.append("Description")
    lines.extend(
        wrap_paragraph(
            story.get("description", ""),
            width,
            initial_indent="  ",
            subsequent_indent="  ",
        )
    )

    dependencies = story.get("dependencies") or []
    if dependencies:
        lines.append("")
        lines.append("Dependencies")
        for dependency in dependencies:
            lines.extend(
                wrap_paragraph(
                    str(dependency),
                    width,
                    initial_indent="  - ",
                    subsequent_indent="    ",
                )
            )

    acceptance_criteria = story.get("acceptanceCriteria") or []
    if acceptance_criteria:
        lines.append("")
        lines.append("Acceptance Criteria")
        for criterion in acceptance_criteria:
            lines.extend(
                wrap_paragraph(
                    str(criterion),
                    width,
                    initial_indent="  - ",
                    subsequent_indent="    ",
                )
            )

    references = story.get("references") or []
    if references:
        lines.append("")
        lines.append("References")
        for reference in references:
            lines.extend(
                wrap_paragraph(
                    str(reference),
                    width,
                    initial_indent="  - ",
                    subsequent_indent="    ",
                )
            )

    updates = story.get("updates") or {}
    if isinstance(updates, dict) and updates:
        lines.append("")
        lines.append("Phase Updates")
        for phase_name, phase_update in updates.items():
            if not isinstance(phase_update, dict):
                continue
            lines.append(f"  [{phase_name}] {phase_update.get('owner', '')}")
            for label in ("summary", "details", "nextStep"):
                value = phase_update.get(label)
                if value in ("", [], {}, None):
                    continue
                if isinstance(value, str):
                    rendered = value
                else:
                    rendered = json.dumps(value, indent=2)
                lines.extend(
                    wrap_paragraph(
                        f"{label}: {rendered}",
                        width,
                        initial_indent="    ",
                        subsequent_indent="    ",
                    )
                )

    return lines


class StoryTUI:
    def __init__(
        self,
        stdscr: curses.window,
        connection: sqlite3.Connection,
        refresh_interval: int = 0,
    ) -> None:
        self.stdscr = stdscr
        self.connection = connection
        self.phases = fetch_workflow_phases(connection)
        self.statuses = DEFAULT_STATUSES
        self.refresh_interval = max(refresh_interval, 0)
        self.story_id_query = ""
        self.stories: list[dict[str, str]] = []
        self.selected_index = 0
        self.list_offset = 0
        self.detail_offset = 0
        self.active_pane = "list"
        self.message = "Loaded story browser."
        self.message_is_error = False
        self.enable_colors()
        self.reload_stories(keep_story_id=False)

    def enable_colors(self) -> None:
        if not curses.has_colors():
            return
        curses.start_color()
        try:
            curses.use_default_colors()
        except curses.error:
            pass
        color_pairs = {
            COLOR_DEFAULT: (curses.COLOR_WHITE, -1),
            COLOR_HEADING: (curses.COLOR_CYAN, -1),
            COLOR_FOOTER: (curses.COLOR_BLACK, curses.COLOR_CYAN),
            COLOR_ACTIVE_ROW: (curses.COLOR_BLACK, curses.COLOR_GREEN),
            COLOR_ACTIVE_PANE: (curses.COLOR_BLACK, curses.COLOR_GREEN),
            COLOR_ERROR: (curses.COLOR_YELLOW, curses.COLOR_RED),
            COLOR_TABLE_HEADER: (curses.COLOR_BLACK, curses.COLOR_WHITE),
            COLOR_STATUS_DRAFT: (curses.COLOR_WHITE, curses.COLOR_MAGENTA),
            COLOR_STATUS_PENDING: (curses.COLOR_BLACK, curses.COLOR_YELLOW),
            COLOR_STATUS_IN_PROGRESS: (curses.COLOR_BLACK, curses.COLOR_GREEN),
            COLOR_STATUS_BLOCKED: (curses.COLOR_WHITE, curses.COLOR_RED),
            COLOR_STATUS_CLOSED: (curses.COLOR_BLACK, curses.COLOR_CYAN),
        }
        for pair_id, (fg, bg) in color_pairs.items():
            try:
                curses.init_pair(pair_id, fg, bg)
            except curses.error:
                continue

    def color(self, pair_id: int, fallback: int = 0) -> int:
        if not curses.has_colors():
            return fallback
        try:
            return curses.color_pair(pair_id)
        except curses.error:
            return fallback

    def set_message(self, message: str, is_error: bool = False) -> None:
        self.message = message
        self.message_is_error = is_error

    def current_summary(self) -> dict[str, str] | None:
        if not self.stories:
            return None
        return self.stories[self.selected_index]

    def current_story(self) -> dict[str, Any] | None:
        summary = self.current_summary()
        if summary is None:
            return None
        return fetch_story_payload(self.connection, summary["id"])

    def reload_stories(self, keep_story_id: bool = True) -> None:
        selected_id = None
        if keep_story_id and self.current_summary() is not None:
            selected_id = self.current_summary()["id"]

        self.stories = fetch_story_summaries(
            self.connection, self.story_id_query or None
        )
        if not self.stories:
            self.selected_index = 0
            self.list_offset = 0
            self.detail_offset = 0
            return

        if selected_id is not None:
            for index, story in enumerate(self.stories):
                if story["id"] == selected_id:
                    self.selected_index = index
                    break
            else:
                self.selected_index = min(self.selected_index, len(self.stories) - 1)
        else:
            self.selected_index = min(self.selected_index, len(self.stories) - 1)
        self.list_offset = min(self.list_offset, self.selected_index)

    def move_selection(self, delta: int, visible_rows: int) -> None:
        if not self.stories:
            return
        self.selected_index = max(
            0, min(len(self.stories) - 1, self.selected_index + delta)
        )
        if self.selected_index < self.list_offset:
            self.list_offset = self.selected_index
        if self.selected_index >= self.list_offset + visible_rows:
            self.list_offset = self.selected_index - visible_rows + 1
        self.detail_offset = 0

    def scroll_details(self, delta: int, max_offset: int) -> None:
        self.detail_offset = max(0, min(max_offset, self.detail_offset + delta))

    def scroll_list(self, delta: int, visible_rows: int) -> None:
        if not self.stories:
            return
        self.move_selection(delta, visible_rows)

    def visible_list_rows(self) -> int:
        height, _ = self.stdscr.getmaxyx()
        return max(height - 5, 1)

    def prompt_input(self, prompt: str) -> str | None:
        height, width = self.stdscr.getmaxyx()
        prompt_width = max(width - 1, 1)
        prompt_text = clip_text(prompt, prompt_width)
        self.draw()
        self.draw_line(height - 1, 0, prompt_width, prompt_text, self.color(COLOR_FOOTER, curses.A_BOLD) | curses.A_BOLD)
        self.stdscr.move(height - 1, min(len(prompt), prompt_width - 1))
        try:
            curses.echo()
            try:
                curses.curs_set(1)
            except curses.error:
                pass
            raw_value = self.stdscr.getstr(
                height - 1,
                min(len(prompt), prompt_width - 1),
                max(prompt_width - len(prompt), 1),
            )
        finally:
            curses.noecho()
            try:
                curses.curs_set(0)
            except curses.error:
                pass
        if raw_value is None:
            return None
        if isinstance(raw_value, bytes):
            return raw_value.decode("utf-8", errors="ignore")
        return str(raw_value)

    def apply_story_search(self, query: str) -> None:
        self.story_id_query = query.strip()
        self.selected_index = 0
        self.list_offset = 0
        self.detail_offset = 0
        self.active_pane = "list"
        self.reload_stories(keep_story_id=False)
        if not self.story_id_query:
            self.set_message("Cleared story search filter.")
            return
        if self.stories:
            self.set_message(
                f"Filter '{self.story_id_query}' matched {len(self.stories)} stor"
                f"{'y' if len(self.stories) == 1 else 'ies'}."
            )
            return
        self.set_message(f"No story ids matched '{self.story_id_query}'.", True)

    def prompt_story_search(self) -> None:
        query = self.prompt_input("Search story id: ")
        if query is None:
            self.set_message("Story search cancelled.")
            return
        self.apply_story_search(query)

    def clear_story_search(self) -> None:
        if not self.story_id_query:
            self.set_message("Story search filter is already clear.")
            return
        self.apply_story_search("")

    def cycle_status(self) -> None:
        story = self.current_story()
        if story is None:
            self.set_message("No story selected.", True)
            return
        current = str(story.get("status", ""))
        try:
            current_index = self.statuses.index(current)
        except ValueError:
            current_index = -1
        story["status"] = self.statuses[(current_index + 1) % len(self.statuses)]
        save_story(self.connection, story)
        self.reload_stories()
        self.set_message(f"Updated status to {story['status']} for {story['id']}.")

    def cycle_phase(self) -> None:
        story = self.current_story()
        if story is None:
            self.set_message("No story selected.", True)
            return
        current = str(story.get("currentPhase", ""))
        try:
            current_index = self.phases.index(current)
        except ValueError:
            current_index = -1
        story["currentPhase"] = self.phases[(current_index + 1) % len(self.phases)]
        save_story(self.connection, story)
        self.reload_stories()
        self.set_message(
            f"Updated currentPhase to {story['currentPhase']} for {story['id']}."
        )

    def toggle_approval(self) -> None:
        story = self.current_story()
        if story is None:
            self.set_message("No story selected.", True)
            return
        approval = story.setdefault("approval", {})
        approval["required"] = bool(approval.get("required", True))
        approval["approvedByUser"] = not bool(approval.get("approvedByUser", False))
        save_story(self.connection, story)
        self.reload_stories()
        self.set_message(
            f"Toggled approval to {approval['approvedByUser']} for {story['id']}."
        )

    def edit_in_editor(self) -> None:
        story = self.current_story()
        if story is None:
            self.set_message("No story selected.", True)
            return

        editor = os.environ.get("EDITOR", "vi")
        temp_path: Path | None = None
        keep_temp = False

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        ) as handle:
            json.dump(story, handle, indent=2)
            handle.write("\n")
            temp_path = Path(handle.name)

        curses.def_prog_mode()
        curses.endwin()
        try:
            subprocess.run(shlex.split(editor) + [str(temp_path)], check=False)
            updated_story = load_json(temp_path)
            validate_story(updated_story)
            save_story(self.connection, updated_story)
            self.reload_stories()
            self.detail_offset = 0
            self.set_message(f"Saved {updated_story['id']} from {temp_path}.")
        except FileNotFoundError:
            keep_temp = True
            self.set_message(
                f"Editor '{editor}' was not found. Temp file kept at {temp_path}.",
                True,
            )
        except (ValueError, json.JSONDecodeError, sqlite3.DatabaseError) as error:
            keep_temp = True
            self.set_message(
                f"Edit failed: {error}. Temp file kept at {temp_path}.",
                True,
            )
        finally:
            curses.reset_prog_mode()
            self.stdscr.refresh()
            if temp_path is not None and temp_path.exists() and not keep_temp:
                temp_path.unlink()

    def draw_line(
        self, y: int, x: int, width: int, text: str, attr: int = 0
    ) -> None:
        if width <= 0:
            return
        safe_text = (
            text.replace("\r\n", " ")
            .replace("\n", " ")
            .replace("\r", " ")
            .replace("\t", "    ")
        )
        try:
            self.stdscr.addnstr(y, x, safe_text.ljust(width), width, attr)
        except curses.error:
            return

    def draw_heading(
        self, y: int, x: int, width: int, title: str, active: bool
    ) -> None:
        attr = self.color(COLOR_ACTIVE_PANE if active else COLOR_HEADING, curses.A_BOLD)
        attr |= curses.A_BOLD
        label = f" {title} "
        self.draw_line(y, x, width, label, attr)

    def status_color(self, status: str) -> int:
        pair_by_status = {
            "draft": COLOR_STATUS_DRAFT,
            "pending": COLOR_STATUS_PENDING,
            "in_progress": COLOR_STATUS_IN_PROGRESS,
            "blocked": COLOR_STATUS_BLOCKED,
            "closed": COLOR_STATUS_CLOSED,
        }
        attr = self.color(pair_by_status.get(status, COLOR_DEFAULT), curses.A_BOLD)
        attr |= curses.A_BOLD
        return attr

    def draw(self) -> int:
        self.stdscr.erase()
        height, width = self.stdscr.getmaxyx()
        if height < 12 or width < 70:
            self.draw_line(0, 0, max(width - 1, 0), "Terminal too small for story TUI.")
            self.draw_line(1, 0, max(width - 1, 0), "Resize to at least 70x12.")
            self.draw_line(3, 0, max(width - 1, 0), "Press q to quit.")
            self.stdscr.refresh()
            return 0

        list_width = max(42, min(58, width // 2))
        detail_x = list_width + 1
        detail_width = width - detail_x - 1
        content_height = height - 6
        list_content_height = max(content_height - LIST_HEADER_HEIGHT, 1)
        detail_content_height = max(content_height - DETAIL_HEADER_HEIGHT, 1)

        header = (
            " storyctl TUI "
        )
        self.draw_line(0, 0, width - 1, header, self.color(COLOR_HEADING, curses.A_BOLD))
        self.draw_line(
            0,
            len(header),
            width - len(header) - 1,
            "SQLite-backed story browser",
            self.color(COLOR_HEADING),
        )
        for row in range(1, height - 1):
            self.draw_line(row, list_width, 1, "|", self.color(COLOR_HEADING))

        visible_rows = max(list_content_height, 1)
        if self.selected_index < 0:
            self.selected_index = 0
        if self.selected_index < self.list_offset:
            self.list_offset = self.selected_index
        if self.selected_index >= self.list_offset + visible_rows:
            self.list_offset = self.selected_index - visible_rows + 1

        stories_heading = "Stories"
        if self.story_id_query:
            stories_heading = f"Stories [id~{self.story_id_query}]"
        self.draw_heading(1, 0, list_width, stories_heading, self.active_pane == "list")
        list_header_attr = self.color(COLOR_TABLE_HEADER, curses.A_BOLD) | curses.A_BOLD
        self.draw_line(
            2,
            0,
            list_width,
            format_list_header(list_width),
            list_header_attr,
        )

        for offset in range(visible_rows):
            story_index = self.list_offset + offset
            y = offset + 3
            if story_index >= len(self.stories):
                self.draw_line(y, 0, list_width, "")
                continue
            story = self.stories[story_index]
            status_cell = clip_text(story.get("status", ""), STATUS_COLUMN_WIDTH)
            phase_cell = clip_text(story.get("current_phase", ""), PHASE_COLUMN_WIDTH)
            story_width = max(list_width - STATUS_COLUMN_WIDTH - PHASE_COLUMN_WIDTH - 2, 0)
            story_cell = format_story_cell(story, story_width)
            if story_index == self.selected_index:
                attribute = self.color(COLOR_ACTIVE_ROW, curses.A_REVERSE) | curses.A_BOLD
            else:
                attribute = 0
            self.draw_line(
                y,
                0,
                STATUS_COLUMN_WIDTH,
                status_cell,
                attribute if story_index == self.selected_index else self.status_color(story.get("status", "")),
            )
            self.draw_line(y, STATUS_COLUMN_WIDTH, 1, " ", attribute)
            self.draw_line(y, STATUS_COLUMN_WIDTH + 1, PHASE_COLUMN_WIDTH, phase_cell, attribute)
            self.draw_line(y, STATUS_COLUMN_WIDTH + PHASE_COLUMN_WIDTH + 1, 1, " ", attribute)
            self.draw_line(
                y,
                STATUS_COLUMN_WIDTH + PHASE_COLUMN_WIDTH + 2,
                story_width,
                story_cell,
                attribute,
            )

        story = self.current_story()
        detail_lines: list[str]
        if story is None:
            detail_lines = ["No stories found in the database."]
            detail_heading = "Details"
            detail_heading_attr = self.color(
                COLOR_ACTIVE_PANE if self.active_pane == "details" else COLOR_HEADING,
                curses.A_BOLD,
            ) | curses.A_BOLD
        else:
            detail_lines = build_story_detail_lines(story, max(detail_width - 1, 20))
            detail_heading = f"Details: {story.get('id', '')}"
            detail_heading_attr = self.status_color(
                str(story.get("status", ""))
            )

        self.draw_line(1, detail_x, detail_width, detail_heading, detail_heading_attr)

        max_detail_offset = max(0, len(detail_lines) - detail_content_height)
        if self.detail_offset > max_detail_offset:
            self.detail_offset = max_detail_offset

        for offset in range(detail_content_height):
            y = offset + 3
            detail_index = self.detail_offset + offset
            line = detail_lines[detail_index] if detail_index < len(detail_lines) else ""
            attr = 0
            if self.active_pane == "details" and detail_index == self.detail_offset:
                attr = self.color(COLOR_ACTIVE_PANE, curses.A_BOLD)
            self.draw_line(y, detail_x, detail_width, line, attr)

        footer_1 = (
            f"Focus: {self.active_pane.upper()} | "
            "Tab: switch pane | Arrows/jk: scroll | "
            "PgUp/PgDn: scroll details | /: search id | c: clear search"
        )
        footer_2 = (
            "s: status | p: phase | a: approval | "
            "e: edit | x: delete | r: reload | q: quit"
        )
        if self.refresh_interval > 0:
            footer_2 = f"{footer_2} | auto-refresh: {self.refresh_interval}s"
        
        footer_attr = self.color(
            COLOR_ERROR if self.message_is_error else COLOR_FOOTER, curses.A_BOLD
        ) | curses.A_BOLD
        
        self.draw_line(height - 3, 0, width - 1, footer_1, footer_attr)
        self.draw_line(height - 2, 0, width - 1, footer_2, footer_attr)
        message_attr = self.color(
            COLOR_ERROR if self.message_is_error else COLOR_DEFAULT,
            curses.A_BOLD if self.message_is_error else 0,
        )
        self.draw_line(height - 1, 0, width - 1, self.message, message_attr)
        self.stdscr.refresh()
        return max_detail_offset

    def prompt_delete(self) -> None:
        story = self.current_story()
        if story is None:
            return
        story_id = story["id"]
        self.set_message(f"Really delete story '{story_id}'? (y/n)")
        self.draw()
        key = self.stdscr.getch()
        if key in (ord("y"), ord("Y")):
            if delete_story(self.connection, story_id):
                self.reload_stories()
                self.set_message(f"Deleted story '{story_id}'.")
            else:
                self.set_message(f"Failed to delete story '{story_id}'.", True)
        else:
            self.set_message("Delete cancelled.")

    def run(self) -> int:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.stdscr.keypad(True)
        if self.refresh_interval > 0:
            self.stdscr.timeout(self.refresh_interval * 1000)
        else:
            self.stdscr.timeout(-1)

        while True:
            max_detail_offset = self.draw()
            visible_rows = self.visible_list_rows()
            key = self.stdscr.getch()
            if key == -1:
                self.reload_stories()
                self.set_message(
                    f"Auto-refreshed stories from SQLite ({self.refresh_interval}s)."
                )
                continue
            if key in (ord("q"), 27):
                return 0
            if key == curses.ascii.TAB:
                self.active_pane = "details" if self.active_pane == "list" else "list"
                self.set_message(f"Focus moved to {self.active_pane} pane.")
                continue
            if key == curses.KEY_LEFT:
                self.active_pane = "list"
                self.set_message("Focus moved to story list.")
                continue
            if key == curses.KEY_RIGHT:
                self.active_pane = "details"
                self.set_message("Focus moved to details pane.")
                continue
            if key in (curses.KEY_UP, ord("k")) and self.active_pane == "list":
                self.scroll_list(-1, visible_rows)
                continue
            if key in (curses.KEY_DOWN, ord("j")) and self.active_pane == "list":
                self.scroll_list(1, visible_rows)
                continue
            if key in (curses.KEY_UP, ord("k")) and self.active_pane == "details":
                self.scroll_details(-1, max_detail_offset)
                continue
            if key in (curses.KEY_DOWN, ord("j")) and self.active_pane == "details":
                self.scroll_details(1, max_detail_offset)
                continue
            if key == curses.KEY_PPAGE:
                self.scroll_details(-10, max_detail_offset)
                continue
            if key == curses.KEY_NPAGE:
                self.scroll_details(10, max_detail_offset)
                continue
            if key == ord("g"):
                if self.active_pane == "list":
                    self.selected_index = 0
                    self.list_offset = 0
                    self.detail_offset = 0
                else:
                    self.detail_offset = 0
                continue
            if key == ord("G") and self.stories:
                if self.active_pane == "list":
                    self.selected_index = len(self.stories) - 1
                    self.list_offset = max(0, len(self.stories) - visible_rows)
                    self.detail_offset = 0
                else:
                    self.detail_offset = max_detail_offset
                continue
            if key == ord("r"):
                self.reload_stories()
                self.set_message("Reloaded stories from SQLite.")
                continue
            if key == ord("/"):
                self.prompt_story_search()
                continue
            if key == ord("c"):
                self.clear_story_search()
                continue
            if key == ord("s"):
                self.cycle_status()
                continue
            if key == ord("p"):
                self.cycle_phase()
                continue
            if key == ord("a"):
                self.toggle_approval()
                continue
            if key == ord("e"):
                self.edit_in_editor()
                continue
            if key == ord("x"):
                self.prompt_delete()
                continue

            self.set_message(
                "Unknown key. Use Left/Right, /, c, q, s, p, a, e, x, r, arrows, PgUp/PgDn.",
                True,
            )


def command_tui(connection: sqlite3.Connection, refresh_interval: int = 0) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Error: TUI requires an interactive terminal.", file=sys.stderr)
        return 1
    if refresh_interval < 0:
        print("Error: --refresh must be 0 or a positive number of seconds.", file=sys.stderr)
        return 1

    try:
        return curses.wrapper(
            lambda stdscr: StoryTUI(stdscr, connection, refresh_interval).run()
        )
    except curses.error as error:
        print(f"Error: unable to start curses TUI ({error}).", file=sys.stderr)
        return 1


def main() -> int:
    args = parse_args()
    try:
        with connect(args.db) as connection:
            if args.command == "migrate":
                migrate(connection, args.source)
                return 0
            if args.command == "status":
                return command_status(connection, args.story_id, args.format)
            if args.command == "search":
                return command_search(connection, args.query, args.format)
            if args.command == "show":
                return command_show(connection, args.story_id)
            if args.command == "upsert":
                return command_upsert(connection, args.input_path)
            if args.command == "delete":
                return command_delete(connection, args.story_id)
            if args.command == "tui":
                return command_tui(connection, args.refresh)
    except FileNotFoundError as error:
        print(f"File not found: {error.filename}", file=sys.stderr)
        return 1
    except (ValueError, sqlite3.DatabaseError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    print("Unknown command.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
