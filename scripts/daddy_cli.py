"""Run the bundled Daddy Reviews CLI from the plugin checkout (no install needed).

Used by the native review skill for scope lifecycle commands, for example::

    python3 "$PLUGIN/scripts/daddy_cli.py" scope-verify --scope-dir DIR
    python3 "$PLUGIN/scripts/daddy_cli.py" scope-release --scope-dir DIR
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from daddy_reviews.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
