"""Auto-bootstrap BlenderSmashing++ workspace inside the custom Blender 4.5 fork."""
import os
import sys

# Walk up from this startup script (or cwd) to locate hammerpp_app portably on any machine
_cur = os.path.abspath(os.path.dirname(__file__))
for _ in range(10):
    if os.path.isdir(os.path.join(_cur, "hammerpp_app")):
        if _cur not in sys.path:
            sys.path.insert(0, _cur)
        break
    _parent = os.path.dirname(_cur)
    if _parent == _cur:
        break
    _cur = _parent

import hammerpp_app


def register():
    hammerpp_app.register()


def unregister():
    hammerpp_app.unregister()
