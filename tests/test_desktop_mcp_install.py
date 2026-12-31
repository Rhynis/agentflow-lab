"""scripts/install_hooks.py --desktop-mcp, always on a temp config file: never Claude Desktop's own."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from bridge_fakes import load

installer = load("install_hooks", "install_hooks_desktop")

OTHERS = {
    "mcpServers": {"files": {"command": "npx", "args": ["-y", "pkg", "/tmp"], "env": {"API_KEY": "s3cret-kéy"}}},
    "globalShortcut": "Alt+Space",
    "preferences": {"ratio": 1.5, "big": 12345678901234567890, "off": False, "none": None, "list": []},
}


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "Claude" / "claude_desktop_config.json"
    path.parent.mkdir()
    path.write_text(json.dumps(OTHERS, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)
    monkeypatch.setenv("AGENTFLOW_DESKTOP_CONFIG", str(path))
    monkeypatch.setenv("AGENTFLOW_HOME", str(tmp_path / "af"))
    return path


def load_config(path):
    return json.loads(path.read_text(encoding="utf-8"))


def backups(path):
    return sorted(path.parent.glob(f"{path.name}.bak-agentflow-*"))


def without_ours(data):
    servers = {k: v for k, v in data["mcpServers"].items() if k != installer.DESKTOP_NAME}
    return json.dumps({**data, "mcpServers": servers}, sort_keys=True)


def test_install_backs_up_and_keeps_everything_else(config, tmp_path, capsys):
    original = config.read_bytes()
    assert installer.main(["--desktop-mcp"]) == 0
    data = load_config(config)
    assert without_ours(data) == json.dumps(OTHERS, sort_keys=True)
    entry = data["mcpServers"][installer.DESKTOP_NAME]
    assert entry["command"] == sys.executable and Path(entry["command"]).is_absolute()
    (script,) = entry["args"]
    assert Path(script).is_absolute() and Path(script).name == "desktop_inbox_mcp.py" and Path(script).is_file()
    assert entry["env"] == {"AGENTFLOW_HOME": str(tmp_path / "af")}
    (backup,) = backups(config)
    assert backup.read_bytes() == original
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    out = capsys.readouterr().out
    assert "restart Claude Desktop" in out and "s3cret" not in out
    assert installer.main(["--desktop-mcp"]) == 0  # nothing to change: no second backup
    assert len(backups(config)) == 1 and "already" in capsys.readouterr().out


def test_check_detects_a_dropped_entry(config, capsys):
    assert installer.main(["--desktop-mcp", "--check"]) == 1
    installer.main(["--desktop-mcp"])
    assert installer.main(["--desktop-mcp", "--check"]) == 0
    data = load_config(config)
    del data["mcpServers"]  # what Claude Desktop is reported to do (anthropics/claude-code#37286)
    config.write_text(json.dumps(data))
    capsys.readouterr()
    assert installer.main(["--desktop-mcp", "--check"]) == 1
    assert "not in" in capsys.readouterr().out
    config.unlink()
    assert installer.main(["--desktop-mcp", "--check"]) == 1 and not config.exists()


def test_check_detects_a_path_that_no_longer_exists(config, capsys):
    installer.main(["--desktop-mcp"])
    data = load_config(config)
    data["mcpServers"][installer.DESKTOP_NAME]["args"] = ["/nowhere/desktop_inbox_mcp.py"]
    config.write_text(json.dumps(data))
    assert installer.main(["--desktop-mcp", "--check"]) == 1
    assert "/nowhere/desktop_inbox_mcp.py" in capsys.readouterr().out


def test_uninstall_removes_only_our_entry(config):
    installer.main(["--desktop-mcp"])
    assert installer.main(["--desktop-mcp", "--uninstall"]) == 0
    assert load_config(config) == OTHERS and len(backups(config)) == 2
    before = config.read_bytes()
    assert installer.main(["--desktop-mcp", "--uninstall"]) == 0
    assert config.read_bytes() == before and len(backups(config)) == 2


def test_dry_run_writes_nothing_and_shows_no_other_server(config, capsys):
    before = config.read_bytes()
    assert installer.main(["--desktop-mcp", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Would" in out and "desktop_inbox_mcp.py" in out and "s3cret" not in out
    assert config.read_bytes() == before and not backups(config)
    installer.main(["--desktop-mcp"])
    before = config.read_bytes()
    assert installer.main(["--desktop-mcp", "--uninstall", "--dry-run"]) == 0
    assert config.read_bytes() == before and len(backups(config)) == 1


def test_install_prints_the_script_editor_step_and_runs_nothing(config, monkeypatch, capsys):
    def refuse(*args, **kwargs):
        raise AssertionError(f"the installer must not run a command: {args}")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(os, "system", refuse)
    step = 'display notification "test" with title "Agent inbox"'
    for argv in (["--desktop-mcp"], ["--desktop-mcp"]):  # a fresh install, then nothing to change
        assert installer.main(argv) == 0
        out = capsys.readouterr().out
        assert step in out and "Script Editor" in out and "Focus" in out
    for argv in (["--desktop-mcp", "--check"], ["--desktop-mcp", "--uninstall"], ["--desktop-mcp", "--dry-run"]):
        assert installer.main(argv) == 0
        assert step not in capsys.readouterr().out


def test_a_missing_config_is_created(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTFLOW_HOME", str(tmp_path / "af"))
    path = tmp_path / "new" / "claude_desktop_config.json"
    assert installer.main(["--desktop-mcp", "--dry-run", "--desktop-config", str(path)]) == 0
    assert not path.parent.exists()
    assert installer.main(["--desktop-mcp", "--desktop-config", str(path)]) == 0
    assert list(load_config(path)["mcpServers"]) == [installer.DESKTOP_NAME]


@pytest.mark.parametrize("bad", ["{not json", "[1]", '{"mcpServers": []}'])
def test_a_config_we_cannot_read_is_left_alone(config, bad, capsys):
    config.write_text(bad)
    assert installer.main(["--desktop-mcp"]) == 1
    assert config.read_text() == bad and not backups(config)
    assert "nothing was written" in capsys.readouterr().out


def test_python_flag_and_venv_warning(config, monkeypatch, capsys):
    other = config.parent / "python3"
    other.write_text("")
    assert installer.main(["--desktop-mcp", "--python", str(other)]) == 0
    assert load_config(config)["mcpServers"][installer.DESKTOP_NAME]["command"] == str(other)
    assert installer.main(["--desktop-mcp", "--python", "/nowhere/python3"]) == 1
    monkeypatch.setattr(installer.sys, "prefix", "/some/venv")
    capsys.readouterr()
    installer.main(["--desktop-mcp", "--dry-run"])
    assert "virtual environment" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [["--check"], ["--desktop-config", "x"], ["--python", "x"], ["--desktop-mcp", "--inbox"], ["--desktop-mcp", "--cards"]],
)
def test_flags_that_do_not_go_together(config, argv):
    with pytest.raises(SystemExit):
        installer.main(argv)


def test_the_default_path_is_claude_desktops(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTFLOW_DESKTOP_CONFIG", raising=False)
    monkeypatch.setattr(installer.Path, "home", lambda: tmp_path)
    assert installer.desktop_config_path(None) == tmp_path / "Library/Application Support/Claude/claude_desktop_config.json"
