import os

import uvicorn

from autosnab.app import create_app


def main() -> None:
    host = os.getenv("AUTOSNAB_HOST", "0.0.0.0")
    port = int(os.getenv("AUTOSNAB_PORT", "8000"))
    uvicorn.run(create_app, factory=True, host=host, port=port)


__all__ = ["create_app", "main"]
