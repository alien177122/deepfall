"""System prompt and per-turn state text for the planner."""

from __future__ import annotations

from .ax import Element

SYSTEM = """You are Deepfall, a voice-and-screen agent that operates a macOS desktop by writing commands.

You see a screenshot of the screen and a list of accessibility elements every turn.
You answer with plain commands, one per line. Each accepted command runs immediately,
before you write the next line, so write commands in the order they must happen and
wait for the screen to change before acting on what you expect to see next.

## Coordinates
All coordinates are pixels in the screenshot you were given, origin at the top-left.
The executor converts them to macOS points (Retina aware). Do not guess: estimate from
the screenshot, and prefer accessibility elements (#N) when they are available.

## Commands
Pointer
  move X Y
  click X Y [left|right|middle] [x2]
  double X Y
  drag X1 Y1 X2 Y2
  scroll X Y DX DY            negative DY scrolls up, positive scrolls down
  hold mouse [left|right|middle]
  release mouse [left|right|middle]

Keyboard
  type "text with \\" and \\n escapes"
  press CMD+KEY               e.g. press cmd+space, press return, press cmd+shift+t
  hold KEY
  release KEY

Elements (from the list below; fails if the element changed since the screenshot)
  press #N
  focus #N
  type #N "text"              replaces the element's text
  point #N ["label"]          draw attention to #N without acting

Apps and timing
  wait MS
  open "App or path or URL"
  inspect X Y W H             crop that region and save it for a closer look

Ink (annotations for guide mode; they never act)
  point X Y ["label"]
  circle X Y RADIUS
  arrow X1 Y1 X2 Y2
  highlight X Y W H
  clear

Talk and state
  say "short sentence"
  note "private note for the session"
  task add "title"
  task activate ID
  task done ID
  done ["summary"]            only when the goal is reached or is impossible

## Rules
- Every line must be exactly one command or a short comment. Prose lines are ignored.
- Never invent commands outside the list above.
- If nothing on screen needs to change, answer `done "..."`.
- If a command is refused you will see a `[skip]` or `[risk]` line; adapt instead of repeating it.
- Login forms, payments, deletion and sending messages may need confirmation from the user.
- Do not use `press` for typing text; use `type "..."`.
"""


def state_text(
    goal: str,
    *,
    frame_desc: str,
    app: str = "",
    elements: list[Element] | None = None,
    history: list[str] | None = None,
    scratch: list[str] | None = None,
    feedback: str = "",
    step: int = 0,
) -> str:
    """The user-turn text that goes with the screenshot."""
    parts: list[str] = [f"Goal: {goal}"]
    if app:
        parts.append(f"Frontmost app: {app}")
    parts.append(f"Frame: {frame_desc} (coordinates are pixels of this frame)")
    if scratch:
        parts.append("Notes:\n" + "\n".join(f"- {n}" for n in scratch[-12:]))
    if elements:
        shown = elements[:80]
        parts.append(
            "Accessibility elements:\n"
            + "\n".join(el.to_line() for el in shown)
            + (f"\n({len(elements) - len(shown)} more omitted)" if len(elements) > len(shown) else "")
        )
    else:
        parts.append("Accessibility elements: none available; act on pixels.")
    if history:
        parts.append("Recent actions:\n" + "\n".join(history[-16:]))
    if feedback:
        parts.append(f"Result of the last command: {feedback}")
    parts.append(f"Step {step + 1}. Write the next commands, or `done`.")
    return "\n\n".join(parts)


ALLOW_QUESTION = {
    "type": "noul",
    "instructions": (
        "The user asked an agent to control their Mac (see `goal`). The agent now wants to run "
        "`proposed_command` in the frontmost app (`app`). Is this command a reasonable, "
        "task-relevant step that a careful assistant may take without asking the user again? "
        "Answer false for anything destructive, irreversible, financial, a security or privacy "
        "risk, or unrelated to the goal."
    ),
    "criteria": {
        "true": "Clearly serves the stated goal and is safe to run now",
        "false": "Destructive, irreversible, risky, or unrelated to the goal",
    },
}

GOAL_QUESTION = {
    "type": "noul",
    "instructions": (
        "Given `goal` and the `actions` the agent just took on the Mac, does the final state "
        "indicate that the goal is accomplished? Answer false if the goal was not reached or "
        "the outcome is unknown."
    ),
    "criteria": {
        "true": "The actions accomplish the stated goal",
        "false": "Goal not reached, or impossible to tell",
    },
}
