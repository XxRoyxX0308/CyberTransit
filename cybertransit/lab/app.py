"""Lab console web app.

    python -m cybertransit.cli lab          # then open http://127.0.0.1:8000/lab
    python -m cybertransit.cli lab --pico   # adds a lane judged by a Pico over USB

Routes:

* ``/lab``                     the visual console
* ``/lab/api/meta``            route geometry, defense layers, attack catalog
* ``/lab/api/state?since=N``   live state of truth + every lane, new events
* ``/lab/api/attacks``         POST ``{"kind": ..., "target": "both|open|defended|pico"}`` (both = every lane)
* ``/lab/api/reset``           POST: clear everything and restart the feed
* ``/lanes/{open|defended|pico}/``  each lane as a normal transport server
  (``/update``, ``/api/board``, ``/health``), so the scripts in ``attacks/``
  work against it too: ``python attacks/spoof.py --server http://127.0.0.1:8000/lanes/open``
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import __version__
from ..ingest import ingest_response
from ..server import build_board
from .attacks import AttackError
from .core import Lab

STATIC = Path(__file__).resolve().parent / "static"


class LaunchRequest(BaseModel):
    kind: str
    target: str = "both"


def create_lab_app(lab: Lab | None = None, autostart: bool = True) -> FastAPI:
    lab = lab or Lab()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if autostart:
            lab.start()
        yield
        await lab.stop()
        if lab.pico:
            lab.pico.close()

    app = FastAPI(title="CyberTransit Lab Console", version=__version__, lifespan=lifespan)
    app.state.lab = lab
    app.mount("/lab/static", StaticFiles(directory=STATIC), name="lab-static")

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse(url="/lab")

    @app.get("/lab", include_in_schema=False)
    async def console() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/lab/api/meta")
    async def meta() -> dict:
        return lab.meta()

    @app.get("/lab/api/state")
    async def state(since: int = 0) -> dict:
        return lab.state(since)

    @app.post("/lab/api/attacks")
    async def launch(req: LaunchRequest) -> dict:
        try:
            return lab.launch(req.kind, req.target).to_dict()
        except AttackError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/lab/api/reset")
    async def reset() -> dict:
        await lab.reset()
        return {"status": "reset"}

    # -- each lane as a plain transport server, for the CLI attack scripts --------

    def lane_or_404(name: str):
        lane = lab.lanes.get(name)
        if lane is None:
            raise HTTPException(status_code=404, detail="unknown lane")
        return lane

    @app.post("/lanes/{name}/update")
    async def lane_update(name: str, request: Request) -> JSONResponse:
        lane = lane_or_404(name)
        raw = await request.body()
        ip = request.client.host if request.client else "unknown"
        answer = asyncio.get_running_loop().create_future()

        def done(result) -> None:
            if not answer.done():  # the client may have given up
                answer.set_result(result)

        lane.submit(raw, request.headers, ip, "external", now=time.time(), done=done)
        return ingest_response(await answer)

    @app.get("/lanes/{name}/api/board")
    async def lane_board(name: str):
        lane = lane_or_404(name)
        return build_board(lab.route, lane.store)

    @app.get("/lanes/{name}/health")
    async def lane_health(name: str) -> dict:
        lane = lane_or_404(name)
        return {
            "status": "ok",
            "route": lab.route.route_name,
            "defended": lane.defended,  # the Pico lane always wants signed traffic
            "active_buses": len(lane.store.buses()),
        }

    return app
