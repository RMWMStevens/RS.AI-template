"""The autopilot's command: `python autopilot.py {command}` (docs/autopilot.md). The code is in autopilot_body.py:
Python compiles a script it starts from source at each run, but keeps the compiled file of one that is loaded
(docs/performance.md). Loaded into this module's names, so `import autopilot` and the add-ons find all of it here."""

import os
from importlib.machinery import SourceFileLoader

_body = os.path.join(os.path.dirname(os.path.abspath(__file__)), "autopilot_body.py")
exec(SourceFileLoader("autopilot_body", _body).get_code("autopilot_body"), globals())
