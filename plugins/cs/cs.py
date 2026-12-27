#!/usr/bin/env python3
import sys

if sys.argv[1:] == ["hook"]:  # runs on every prompt: load as little as possible
    from cs_tool.hook import main
    sys.exit(main())

if sys.argv[1:] == ["refresh-wrapper"]:  # runs at every session start
    from cs_tool.setup import refresh_main
    sys.exit(refresh_main())

from cs_tool.cli import main  # noqa: E402

sys.exit(main(sys.argv[1:]))
