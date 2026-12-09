"""Prompt builders for the three roles. Kept apart from the graph so wording changes are easy to review."""

from typing import Any

PASS_MARKER = "ALL TESTS PASSED"
REVIEW_STDOUT_CHARS = 800


def planner_prompt(task: str, plan: str | None = None, feedback: str | None = None) -> str:
    """Ask for a short plan plus acceptance checks; include the failed plan when re-planning."""
    prompt = f"ROLE: planner.\nTask: {task}\n"
    if feedback:
        prompt += f"\nYour previous plan did not work out. Previous plan:\n{plan or ''}\nProblem reported:\n{feedback}\nWrite a better plan.\n"
    return prompt + (
        "\nReply in exactly two sections:\n"
        "## Plan\nAt most 6 short bullets: function signatures, approach, edge cases.\n"
        "## Acceptance\nConcrete checks the coder must turn into `assert` statements (input -> expected output).\n"
        "Do not write the implementation."
    )


def coder_prompt(state: dict[str, Any], attempt: int, max_attempts: int) -> str:
    """Ask for one runnable script with the implementation and assert-based tests."""
    prompt = (
        f"ROLE: coder (attempt {attempt}/{max_attempts}).\nTask: {state['task']}\n\n"
        f"Plan and acceptance from the planner:\n{state.get('plan') or '(no plan: work directly from the task)'}\n"
    )
    if state.get("code"):
        prompt += f"\nYour previous code:\n```python\n{state['code']}\n```\nProblem to fix:\n{state.get('feedback', '')}\n"
    return prompt + (
        "\nReturn ONE ```python block: a complete runnable script with the implementation,\n"
        f'then assert-based tests for every acceptance check, then print("{PASS_MARKER}").'
    )


def reviewer_prompt(state: dict[str, Any]) -> str:
    """Ask for a JSON verdict on code that already passed its own tests."""
    stdout = state["exec_result"]["stdout"][-REVIEW_STDOUT_CHARS:]
    return (
        f"ROLE: reviewer.\nTask: {state['task']}\n\nPlan and acceptance:\n{state.get('plan') or '(none)'}\n\n"
        f"Code under review (it already ran and passed its own tests):\n```python\n{state['code']}\n```\n"
        f"stdout: {stdout}\n\n"
        "Check: are all acceptance checks really tested? Missing edge cases? Obvious bugs or bad style?\n"
        "Reply with ONLY a JSON object:\n"
        '{"verdict": "approve" | "revise", "feedback": "<what to change, empty if approve>"}'
    )
