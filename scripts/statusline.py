"""Status line for Claude Code. The code is in statusline_body.py: Python compiles a script it starts from source at each
run, but keeps the compiled file of one that is loaded, and this runs after every reply (docs/performance.md)."""

import os
from importlib.machinery import SourceFileLoader

_body = os.path.join(os.path.dirname(os.path.abspath(__file__)), "statusline_body.py")
exec(SourceFileLoader("statusline_body", _body).get_code("statusline_body"), globals())
