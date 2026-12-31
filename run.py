from __future__ import annotations

import os
import uvicorn

if __name__ == "__main__":
    dev_reload = os.getenv("DEV_RELOAD", "0") == "1"
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=dev_reload,
        http="httptools",
    )
    