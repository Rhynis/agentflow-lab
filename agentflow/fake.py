"""A scripted model, to watch the flow without spending tokens (DEFAULT_MODEL=fake:demo).

The script deliberately walks every branch of the graph:
  coder attempt 1: buggy code -> tests fail -> gate sends it back (the reviewer is never called)
  coder attempt 2: correct code -> reviewer asks for an empty-string test
  coder attempt 3: adds the test -> reviewer approves
"""

PLAN = """## Plan
- `roman_to_int(s: str) -> int`
- Map each symbol to its value; scan left to right
- If a symbol is smaller than the next one, subtract it, otherwise add it
- Empty string returns 0
## Acceptance
- "III" -> 3
- "IV" -> 4
- "MCMXCIV" -> 1994
- "" -> 0"""

BUGGY = """```python
VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

def roman_to_int(s: str) -> int:
    return sum(VALUES[c] for c in s)  # bug: ignores subtraction (IV)

assert roman_to_int("III") == 3
assert roman_to_int("IV") == 4
assert roman_to_int("MCMXCIV") == 1994
print("ALL TESTS PASSED")
```"""

FIXED = """```python
VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

def roman_to_int(s: str) -> int:
    total = 0
    for i, c in enumerate(s):
        v = VALUES[c]
        if i + 1 < len(s) and v < VALUES[s[i + 1]]:
            total -= v
        else:
            total += v
    return total

assert roman_to_int("III") == 3
assert roman_to_int("IV") == 4
assert roman_to_int("MCMXCIV") == 1994
EMPTY_TEST
print("ALL TESTS PASSED")
```"""


APPROVE = '{"verdict": "approve", "feedback": ""}'
REVISE = '{"verdict": "revise", "feedback": "Acceptance says \\"\\" -> 0 but there is no test for the empty string."}'
EMPTY_TEST = 'assert roman_to_int("") == 0'


def _coder(prompt: str) -> str:
    if "attempt 1/" in prompt:
        return BUGGY
    return FIXED.replace("EMPTY_TEST", "" if "attempt 2/" in prompt else EMPTY_TEST)


def respond(role: str, history: list[dict[str, str]]) -> str:
    """Return the scripted answer for a role, given the conversation so far."""
    prompt = history[-1]["content"]
    if role == "planner":
        return PLAN
    if role == "coder":
        return _coder(prompt)
    if role == "reviewer":
        return APPROVE if EMPTY_TEST in prompt else REVISE
    return ""
