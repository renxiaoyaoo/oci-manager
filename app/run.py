from __future__ import annotations

import os

import uvicorn


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=os.environ.get("APP_BIND_ADDRESS", "127.0.0.1"),
        port=int(os.environ.get("APP_PORT", "8787")),
        proxy_headers=False,
    )
