"""The operations dashboard (stage-2 spec, "Dashboard"): a page and its two assets, served by
the service itself from `static/`, with nothing loaded from any other host. The page reads the
fleet in the browser with the token typed into it; see static/app.js."""
import os

_HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
_ASSETS = {
    (): ("dashboard.html", "text/html; charset=utf-8"),
    ("app.js",): ("app.js", "text/javascript; charset=utf-8"),
    ("app.css",): ("app.css", "text/css; charset=utf-8"),
}
_CACHE = {}


def asset(rest):
    """(body bytes, content type) for /dashboard, /dashboard/app.js or /dashboard/app.css."""
    found = _ASSETS.get(tuple(rest))
    if found is None:
        return None
    name, content_type = found
    if name not in _CACHE:
        with open(os.path.join(_HERE, name), "rb") as fh:
            _CACHE[name] = fh.read()
    return _CACHE[name], content_type
