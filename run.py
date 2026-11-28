"""Development entry point:  python run.py   ->  http://127.0.0.1:5050

Production uses gunicorn (Dockerfile / Railway) or api/index.py (Vercel).

The default port is 5050, not Flask's usual 5000: on macOS, port 5000 belongs to AirPlay Receiver,
whose encrypted connections then reach this plain-HTTP server and fill the log with
"Bad request version" lines (and Flask may not be able to bind the port at all).
"""
import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5050"))
    print(f"\n  HealthBridge is running at http://{host}:{port}  (plain HTTP – do not use https:// locally)\n")
    app.run(host=host, port=port)
