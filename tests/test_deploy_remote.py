from __future__ import annotations

import re
import subprocess
from pathlib import Path

SCRIPT = Path("scripts/deploy_remote.sh")


def test_deploy_rsync_keeps_env_off_the_delete_sync(tmp_path: Path) -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    block = script.split("rsync ", 1)[1].split("\n\n", 1)[0]
    assert block.startswith("-az --delete")
    excludes = re.findall(r"--exclude '([^']*)'", block)
    assert ".env" in excludes
    assert "scp" not in script
    assert ".env" not in script.split("rsync ", 1)[0]

    source = tmp_path / "src"
    dest = tmp_path / "dst"
    source.mkdir()
    dest.mkdir()
    (source / "plants.yaml").write_text("plants: []\n", encoding="utf-8")
    (source / ".env").write_text("SERVICE_CALLBACK_TOKEN=local-placeholder\n", encoding="utf-8")
    (source / ".env.example").write_text("SERVICE_CALLBACK_TOKEN=\n", encoding="utf-8")
    (dest / ".env").write_text("SERVICE_CALLBACK_TOKEN=remote-placeholder\n", encoding="utf-8")
    (dest / "stale.txt").write_text("gone\n", encoding="utf-8")

    command = ["rsync", "-a", "--delete"]
    for pattern in excludes:
        command.extend(["--exclude", pattern])
    command.extend([f"{source}/", f"{dest}/"])
    subprocess.run(command, check=True)

    assert (dest / ".env").read_text(encoding="utf-8") == (
        "SERVICE_CALLBACK_TOKEN=remote-placeholder\n"
    )
    assert (dest / "plants.yaml").read_text(encoding="utf-8") == "plants: []\n"
    assert (dest / ".env.example").is_file()
    assert not (dest / "stale.txt").exists()
    assert "remote-placeholder" not in (source / ".env").read_text(encoding="utf-8")
