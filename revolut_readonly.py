"""Read-only Revolut X REST integration. No order placement or secret logging."""
import base64
import json
import os
import threading
import time
from urllib.parse import urlencode
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

from cryptography.hazmat.primitives.serialization import load_pem_private_key
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE = "https://revx.revolut.com"
PATH = "/api/1.0/balances"

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class ReadError(Exception):
    pass

def signed_get(path, params=None):
    if path not in {PATH, "/api/1.0/tickers", "/api/1.0/configuration/pairs", "/api/1.0/orders/active", "/api/1.0/orders/historical"} and not re.fullmatch(r"/api/1.0/(candles|order-book)/[A-Z0-9]{1,20}-[A-Z0-9]{1,20}", path):
        raise ReadError("READ_ONLY_PATH_REQUIRED")
    query = urlencode(params or {})
    api_key = os.environ.get("REVOLUT_X_API_KEY", "").strip()
    pem = os.environ.get("REVOLUT_X_PRIVATE_KEY", "").strip().replace("\\n", "\n")
    if not api_key or not pem:
        raise ReadError("NOT_CONFIGURED")
    if len(api_key) != 64 or not api_key.isascii() or not api_key.isalnum():
        raise ReadError("INVALID_API_KEY_FORMAT")
    try:
        private_key = load_pem_private_key(pem.encode("utf-8"), password=None)
        if not isinstance(private_key, Ed25519PrivateKey):
            raise ValueError()
        timestamp = str(time.time_ns() // 1_000_000)
        message = (timestamp + "GET" + path + query).encode("utf-8")
        signature = base64.b64encode(private_key.sign(message)).decode("ascii")
    except (ValueError, TypeError, UnicodeError):
        raise ReadError("INVALID_ED25519_PRIVATE_KEY") from None
    req = Request(BASE + path + ("?" + query if query else ""), method="GET", headers={
        "X-Revx-API-Key": api_key,
        "X-Revx-Timestamp": timestamp,
        "X-Revx-Signature": signature,
        "Accept": "application/json",
    })
    try:
        with build_opener(_NoRedirect()).open(req, timeout=12) as res:
            data = json.loads(res.read(2_000_000))
        if not isinstance(data, (list, dict)):
            raise ReadError("INVALID_RESPONSE")
        return data
    except HTTPError as exc:
        raise ReadError("HTTP_" + str(exc.code)) from None
    except (URLError, TimeoutError, OSError):
        raise ReadError("NETWORK_ERROR") from None
    except (ValueError, UnicodeError):
        raise ReadError("INVALID_RESPONSE") from None

def fetch_balances():
    return signed_get(PATH)


def register_readonly(app, require_token):
    from flask import jsonify
    from revolut_lab import register_lab
    register_lab(app, require_token, signed_get, ReadError)
    lock = threading.Lock()
    started = False

    def probe():
        try:
            fetch_balances()
            print("REVOLUT_X_READ_ONLY: AUTHENTICATED", flush=True)
        except ReadError as exc:
            print("REVOLUT_X_READ_ONLY: " + str(exc), flush=True)
        except Exception:
            print("REVOLUT_X_READ_ONLY: UNEXPECTED_ERROR", flush=True)

    @app.before_request
    def revolut_probe_once():
        nonlocal started
        with lock:
            if not started:
                started = True
                threading.Thread(target=probe, daemon=True, name="revx-read-probe").start()

    @app.get("/revolut-x/balances")
    def revolut_balances():
        if not require_token():
            return jsonify({"ok": False, "reason": "AUTH_REQUIRED"}), 401
        try:
            return jsonify({"ok": True, "mode": "READ_ONLY", "balances": fetch_balances()})
        except ReadError as exc:
            return jsonify({"ok": False, "reason": str(exc)}), 503
        except Exception:
            return jsonify({"ok": False, "reason": "UNEXPECTED_ERROR"}), 503
