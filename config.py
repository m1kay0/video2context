"""Configuration shared by the standalone and hosted web entry points."""
from urllib.parse import urlsplit


def validate_web_config(password, origin, session_secret=None):
    if not isinstance(password, str) or len(password.strip()) < 16:
        raise ValueError("V2C_PASSWORD must be at least 16 characters.")
    try:
        parsed = urlsplit(origin)
        port = parsed.port
    except (TypeError, ValueError):
        parsed = None
    if (not parsed or not origin or any(c.isspace() for c in origin)
            or parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.path or parsed.query or parsed.fragment or parsed.username is not None
            or "?" in origin or "#" in origin or (port is not None and port == 0)
            or (parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"))):
        raise ValueError("V2C_PUBLIC_ORIGIN must be an HTTPS origin or an HTTP loopback origin.")
    if parsed.scheme == "https" or session_secret is not None:
        if not isinstance(session_secret, str) or len(session_secret.strip()) < 32:
            raise ValueError("V2C_SESSION_SECRET must be at least 32 characters.")
    return parsed


def load_web_config(env, *, hosted=False):
    hosted = hosted or env.get("V2C_ENV", "").lower() == "production"
    password = env.get("V2C_PASSWORD")
    origin = env.get("V2C_PUBLIC_ORIGIN", "" if hosted else "http://localhost:8080")
    secret = env.get("V2C_SESSION_SECRET") or ("" if hosted else None)
    validate_web_config(password, origin, secret)
    return password, origin, secret
