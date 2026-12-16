import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "install_hooks", Path(__file__).resolve().parent.parent / "scripts/install_hooks.py"
)
hooks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hooks)

MINE = {
    "model": "sonnet",
    "hooks": {"PostToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "ruff format ."}]}]},
}


def test_install_is_idempotent_and_keeps_other_hooks():
    once = hooks.apply(MINE, 4317, uninstall=False)
    twice = hooks.apply(once, 4317, uninstall=False)
    assert once == twice
    assert twice["model"] == "sonnet" and twice["hooks"]["PostToolUse"] == MINE["hooks"]["PostToolUse"]
    assert hooks.MARK in twice["hooks"]["Notification"][0]["hooks"][0]["command"]
    assert hooks.apply(twice, 4317, uninstall=True) == MINE


def test_cli_backs_up_and_uninstalls(tmp_path, capsys):
    settings = tmp_path / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps(MINE))
    hooks.main(["--project", str(tmp_path), "--dry-run"])
    assert "Would write" in capsys.readouterr().out and json.loads(settings.read_text()) == MINE
    hooks.main(["--project", str(tmp_path)])
    assert "Notification" in json.loads(settings.read_text())["hooks"]
    assert list(settings.parent.glob("settings.local.json.bak-agentflow-*"))
    hooks.main(["--project", str(tmp_path), "--uninstall"])
    assert json.loads(settings.read_text()) == MINE


def test_inbox_flag_adds_prompt_and_stop_hooks_and_plain_install_keeps_them():
    with_inbox = hooks.apply(MINE, 4317, uninstall=False, inbox=True)
    assert hooks.apply(with_inbox, 4317, uninstall=False, inbox=True) == with_inbox
    for ev in ("UserPromptSubmit", "Stop"):
        (cmd,) = with_inbox["hooks"][ev][0]["hooks"]
        assert hooks.INBOX_MARK in cmd["command"] and "inbox_hook.py" in cmd["command"] and cmd["command"].count("|| true") == 1
        assert "channels" not in cmd["command"]  # the installer never opts a session into a channel
    assert hooks.apply(with_inbox, 4317, uninstall=False)["hooks"]["Stop"] == with_inbox["hooks"]["Stop"]
    assert hooks.apply(with_inbox, 4317, uninstall=True) == MINE


def test_cli_inbox_flag(tmp_path):
    hooks.main(["--project", str(tmp_path), "--inbox"])
    written = json.loads((tmp_path / ".claude" / "settings.local.json").read_text())
    assert {"Notification", "UserPromptSubmit", "Stop"} <= set(written["hooks"])
