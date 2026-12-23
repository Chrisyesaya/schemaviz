"""Record the images in docs/images by running the real commands on the example schema."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path

from rich.console import Console
from typer.testing import CliRunner

from schemaviz import cli

ROOT = Path(__file__).parent.parent
SHOTS = {
    "plan": ["plan"],
    "preview": ["preview", "-n", "3", "-t", "users=40", "-t", "orders=60"],
    "verify": ["verify"],
}


def main() -> None:
    ddl = (ROOT / "examples" / "shop.sql").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        os.chdir(folder)
        connection = sqlite3.connect("shop_dev.db")
        connection.executescript(ddl)
        connection.close()
        os.environ["DATABASE_URL"] = "sqlite:///shop_dev.db"
        runner = CliRunner()
        assert runner.invoke(cli.app, ["apply", "--confirm", "shop_dev.db"]).exit_code == 0
        for name, args in SHOTS.items():
            with open(os.devnull, "w", encoding="utf-8") as sink:
                cli.out = Console(record=True, width=128, file=sink, force_terminal=True)
                assert runner.invoke(cli.app, args).exit_code == 0
                title = f"schemaviz {' '.join(args)}"
                cli.out.save_svg(str(ROOT / "docs" / "images" / f"{name}.svg"), title=title)
        os.chdir(ROOT)


if __name__ == "__main__":
    main()
