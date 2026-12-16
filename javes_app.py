"""Entry point for the packaged ``Javes.exe``.

Double-clicking the executable (no arguments) starts the HUD and opens the
browser - the same experience as ``Start-Javes-HUD.bat``, but with no WSL2,
no Python install and no batch launcher required.

Anything else is handed straight to the normal command line, so::

    Javes.exe --check
    Javes.exe --plan "what time is it and what is the git status?"
    Javes.exe --say "remember my name is Sam"
    Javes.exe --hud --port 9000

behave exactly like ``python main.py ...`` / ``python hud.py ...``.

Running from source is unaffected: ``python javes_app.py`` behaves the same
way, and ``python main.py`` still drops into the normal text chat.
"""

from __future__ import annotations

import sys

# Options that belong to the HUD rather than to the CLI.
_HUD_FLAGS = {"--hud", "--host", "--port", "--approval-timeout"}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    if not argv:
        # Double-click: bring up the HUD and open the browser.
        from hud import main as hud_main

        return hud_main([], open_browser=True)

    if argv[0] == "--hud":
        # Explicit request, with the remaining options passed through.
        from hud import main as hud_main

        return hud_main(argv[1:], open_browser=True)

    if argv[0] in _HUD_FLAGS:
        # e.g. ``Javes.exe --port 9000`` should still start the HUD.
        from hud import main as hud_main

        return hud_main(argv, open_browser=True)

    # Everything else is the regular CLI.
    from main import main as cli_main

    return cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
