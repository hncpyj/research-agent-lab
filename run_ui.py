"""
Start the AI Research Agent web UI.

Usage:
    python run_ui.py              # default: http://localhost:8000
    python run_ui.py --port 8080
    python run_ui.py --host 0.0.0.0 --port 8080
"""

import argparse
import os
import sys
import webbrowser
import threading
import time

# RUNNER_PYTHON (interpreter for Phase 6 experiment subprocesses — point this
# at a GPU/CUDA-enabled env if training needs it) and RUNNER_MAX_FIX_ATTEMPTS
# (set to 0 to stop the auto-fix loop from overwriting manually-edited
# scripts) are read from your own .env file — see .env.example. They used to
# be hardcoded here to one machine's local conda path, which broke for
# everyone else who ran this script; config.py's own defaults (current
# interpreter, 3 attempts) now apply unless you override them in .env.

def parse_args():
    p = argparse.ArgumentParser(description="AI Research Agent – Web UI")
    p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8000, help="Port (default: 8000)")
    p.add_argument("--no-browser", action="store_true", help="Don't auto-open browser")
    p.add_argument("--reload", action="store_true", help="Enable hot-reload (dev mode)")
    p.add_argument("--allow-insecure", action="store_true",
                   help="Bind a non-localhost address without an access gate (not advised)")
    return p.parse_args()


def _loopback(host: str) -> bool:
    import ipaddress
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _dual_stack_socket(host: str, port: int):
    """
    A listening socket that accepts both IPv4 and IPv6, or None.

    asyncio sets IPV6_V6ONLY on every AF_INET6 socket it creates, so asking
    uvicorn to bind "::" would listen on IPv6 *only* and refuse IPv4. Binding
    "0.0.0.0" has the mirror problem: a proxy that reaches the container over
    IPv6 finds nothing accepting, and every request fails before it reaches
    the application -- no log line, nothing to debug. Building the socket here
    and handing it to uvicorn is the only way to get both.
    """
    import socket
    if host not in ("::", "0.0.0.0") or not socket.has_dualstack_ipv6():
        return None
    try:
        return socket.create_server(("::", port), family=socket.AF_INET6,
                                    dualstack_ipv6=True, reuse_port=False)
    except OSError:                                # no IPv6 on this host
        return None


def _serve(sock, **kwargs) -> None:
    """
    The single place the server actually starts listening, so a test has one
    thing to intercept. There are two paths because uvicorn.run() cannot be
    given a socket, and a socket is the only way to get a dual-stack listener.
    """
    import uvicorn
    if sock is None:
        uvicorn.run("ui.app:app", **kwargs)
        return
    with sock:
        # uvicorn prints no "Uvicorn running on ..." line when it is handed a
        # socket, and that line is the only evidence in a deployment log of
        # what the process is actually accepting on. Print it here.
        bound = sock.getsockname()
        print(f"  Listening on [{bound[0]}]:{bound[1]} (IPv4 and IPv6)", flush=True)
        uvicorn.Server(uvicorn.Config("ui.app:app", **kwargs)).run(sockets=[sock])


def main():
    args = parse_args()

    try:
        import uvicorn
    except ImportError:
        print("ERROR: uvicorn not installed.")
        print("Run: pip install fastapi uvicorn[standard] websockets")
        sys.exit(1)

    import config

    # Non-local service binding requires a real access gate. A hosted service
    # may use account sessions instead of the legacy shared UI_TOKEN, but only
    # after an account already exists in its persistent database. This keeps a
    # brand-new public deployment from letting the first visitor claim owner.
    account_auth_ready = False
    if config.HOSTED and not config.UI_TOKEN:
        try:
            from memory.accounts import accounts_exist
            account_auth_ready = accounts_exist()
        except Exception as exc:
            # Swallowing this silently turns every database problem into the
            # generic refusal below, which names no cause and leaves a failed
            # deployment with nothing to go on.
            print(f"  Could not read accounts: {type(exc).__name__}: {exc}")
            account_auth_ready = False
    if (not _loopback(args.host) and not config.UI_TOKEN and
            not account_auth_ready and not args.allow_insecure):
        from memory import database
        backend = ("PostgreSQL via DATABASE_URL" if database.using_postgres()
                   else f"SQLite under DATA_DIR={config.DATA_DIR}")
        print(f"\n  Refusing to serve on {args.host} with no access gate configured.")
        print(f"  HOSTED={config.HOSTED}  database={backend}")
        print("  Set UI_TOKEN, bootstrap an owner account on persistent storage, or pass")
        print("  --allow-insecure only when this network is trusted.\n")
        sys.exit(2)

    url = f"http://{args.host}:{args.port}"
    # A hosted URL is recorded by reverse proxies and deployment logs. Never
    # put a hosted access token in that URL; the login form sends it in a POST
    # body and stores it in an HttpOnly cookie.
    if config.UI_TOKEN and not config.HOSTED:
        url += f"/?token={config.UI_TOKEN}"
    print("\n  AI Research Agent UI")
    print("  ─────────────────────────────────")
    print(f"  URL: {url}")
    if config.UI_TOKEN:
        print("  A token is required on every request (UI_TOKEN).")
    elif account_auth_ready:
        print("  Account authentication protects private application routes.")
    print("  Press Ctrl+C to stop.\n")

    if not args.no_browser:
        def open_browser():
            time.sleep(1.2)
            webbrowser.open(url)
        threading.Thread(target=open_browser, daemon=True).start()

    run_kwargs = dict(
        host=args.host,
        port=args.port,
        reload=args.reload,
        # Hosted, uvicorn's own startup line ("Uvicorn running on ...")
        # is the only evidence in a deployment log that the socket was
        # actually opened, and on which port. It is logged at info, so
        # warning hides it and a failed health check looks identical to
        # an app that never finished starting.
        log_level="info" if config.HOSTED else "warning",
        # One worker, always: the gates, the running pipelines and the stop
        # button all live in this process's memory, so a second worker would
        # answer requests about runs it cannot see.
        workers=1,
        # Behind a proxy (a hosted deployment), the client address and the
        # https scheme arrive in headers; without this every request looks
        # like it came from the proxy over plain http.
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )

    _serve(None if args.reload else _dual_stack_socket(args.host, args.port),
           **run_kwargs)


if __name__ == "__main__":
    main()
