"""Open the built web interface against an isolated, persistent local preview directory."""
import asyncio
import sys
import webbrowser
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from printos.core.config import Settings, set_settings
from printos.main import create_app


async def preview():
    if not (ROOT / "frontend/dist/index.html").exists():
        raise SystemExit("Missing frontend/dist. Run npm --prefix frontend run build.")
    settings = Settings(data_dir=ROOT / "data/preview", port=8766)
    set_settings(settings)
    server = uvicorn.Server(uvicorn.Config(create_app(), host=settings.host, port=settings.port,
                                           access_log=False, timeout_graceful_shutdown=3))
    task = asyncio.create_task(server.serve())
    while not server.started and not task.done():
        await asyncio.sleep(.1)
    if server.started:
        url = f"http://{settings.host}:{settings.port}/?token={settings.token}"
        if not await asyncio.to_thread(webbrowser.open, url):
            print(url, flush=True)
    await task


if __name__ == "__main__":
    asyncio.run(preview())
