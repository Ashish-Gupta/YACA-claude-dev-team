# Dev Team — Scrum Master Agent System

An AI-powered Agile development team running natively in Claude Code.

## Agents

All agents live in `.claude/agents/`. Claude Code automatically discovers and can spawn them.

| Agent | Model | Role |
|---|---|---|
| **scrum-master** | Opus 4.6 | Orchestrator — sprint planning, backlog, team coordination |
| **product-owner** | Opus 4.6 | Research, user stories, acceptance criteria, milestones |
| **ux-designer** | Sonnet 4.6 | User flows, wireframes, component specs, style guide |
| **architect** | Opus 4.6 | System design, ADRs, tech specs |
| **developer** | Sonnet 4.6 | Feature implementation, bug fixes |
| **tester** | Sonnet 4.6 | Tests, QA, bug reports |
| **reviewer** | Sonnet 4.6 | Code review, security audit |
| **devops** | Haiku 4.5 | CI/CD, Docker, deployment |

## How to Use

Invoke the Scrum Master agent from Claude Code and give it a command:

```
plan: As a user I want to log in with email and password
sprint start: Ship the authentication feature
sprint status
standup
sprint end
retro
```

The Scrum Master orchestrates the full team — product-owner defines, ux-designer designs, architect plans, developer builds, tester validates, reviewer approves — advancing each story through phases in `stories.db`.

## Tools

All tools live in `.claude/tools/`.

### `storyctl.py` — Story & Backlog Management (SQLite)

```bash
# List all stories
python .claude/tools/storyctl.py status
python .claude/tools/storyctl.py status --format json

# Show / search / delete
python .claude/tools/storyctl.py show <story_id>
python .claude/tools/storyctl.py search <query>
python .claude/tools/storyctl.py delete <story_id>

# Create or update a story (upsert via stdin)
python .claude/tools/storyctl.py upsert - <<'EOF'
{
  "id": "STORY-001",
  "title": "...",
  "description": "...",
  "acceptanceCriteria": ["Given ... when ... then ..."],
  "references": [],
  "status": "pending",
  "currentPhase": "product",
  "updates": [],
  "effortLevel": 5
}
EOF

# Interactive TUI browser
python .claude/tools/storyctl.py tui
```

**Story lifecycle — `currentPhase` values:**
`product` → `design` → `implementation` → `test` → `review` → `deployment` → `approval` → `closed`

**Story `status` values:** `draft` · `pending` · `in_progress` · `blocked` · `closed`

### `sprint_manager.py` — Sprint Lifecycle

```bash
python .claude/tools/sprint_manager.py status
python .claude/tools/sprint_manager.py start --goal "Ship auth" --duration 14
python .claude/tools/sprint_manager.py end
python .claude/tools/sprint_manager.py standup
python .claude/tools/sprint_manager.py log "STORY-001 passed review"
```

## Data & Docs

| Path | Owner | Contents |
|---|---|---|
| `.claude/tools/stories.db` | storyctl.py | Story database (source of truth) |
| `data/sprints/sprint_N.json` | sprint_manager.py | Sprint state |
| `data/reports/` | sprint_manager.py | Sprint completion reports |
| `docs/milestones/` | product-owner | Milestone plans |
| `docs/design/flows/` | ux-designer | User flow diagrams |
| `docs/design/wireframes/` | ux-designer | Screen wireframes |
| `docs/design/components/` | ux-designer | Component specs |
| `docs/design/style-guide.md` | ux-designer | Color/type/spacing tokens |
| `docs/architecture/` | architect | ADRs and technical specs |
