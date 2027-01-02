"""Serve forecasts from a single validated snapshot at a time."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
import logging
import os
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StringConstraints

from optcg.inference.labels import read_labels
from optcg.inference.replay import load_replay
from optcg.inference.service import Forecast, SnapshotInfo, StartupError, UnknownLeader, load_snapshot, predict


CARD_LABELS = read_labels()

LeaderID = Annotated[str, StringConstraints(strip_whitespace=True, max_length=32,
                                           pattern=r"^[A-Z0-9]+-[0-9]+$")]


class Matchup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    leader_1: LeaderID
    leader_2: LeaderID


def next_check(now: datetime, seconds: float) -> datetime:
    """Move the 28-day window at midnight UTC even if no new event arrived."""
    tomorrow = datetime.combine(now.date() + timedelta(days=1), time.min, tzinfo=UTC)
    return min(now + timedelta(seconds=seconds), tomorrow)


def create_app(loader=load_snapshot, log_path=Path("data/inference/forecasts.sqlite3"),
               *, refresh_loader=load_snapshot, refresh_seconds=1800, retry_seconds=300):
    cloud = bool(os.getenv("K_SERVICE"))

    # A launcher can supply an already checked first snapshot. Subsequent
    # loads must query both services without prompting for keys in the browser.
    async def update(app, read):
        try:
            fresh = await asyncio.to_thread(read)
            if fresh.info.mode == "live" and fresh.info.as_of != datetime.now(UTC).date():
                raise StartupError("The UTC date changed while loading results.")
        except Exception as error:
            # Do not expose SDK exceptions containing credentials to callers.
            reason = str(error) if isinstance(error, StartupError) else "Could not load the forecast."
            logging.error("%s (%s)", reason, type(error.__cause__ or error).__name__)
            app.state.load_error = "Forecast temporarily unavailable." if cloud else reason
            previous = app.state.snapshot
            if previous is not None:
                warning = "Update failed. Using the last verified data and model. Retrying automatically."
                info = previous.info.model_copy(update={"refresh_error": warning})
                app.state.snapshot = replace(previous, info=info)
            return
        # One assignment publishes the model and its history together. A
        # prediction already in progress keeps its own consistent reference.
        app.state.snapshot = fresh
        app.state.load_error = None

    def schedule_check(app):
        delay = retry_seconds if app.state.load_error else refresh_seconds
        app.state.due = next_check(datetime.now(UTC), delay)

    async def refresh(app):
        while True:
            # Recheck wall time on a sleeping laptop. Only this task reads
            # remote sources, so concurrent browser tabs cannot start extra jobs.
            while (remaining := (app.state.due - datetime.now(UTC)).total_seconds()) > 0:
                await asyncio.sleep(min(remaining, 30))
            await update(app, refresh_loader)
            schedule_check(app)

    @asynccontextmanager
    async def lifespan(app):
        app.state.snapshot = None
        app.state.due = None
        await update(app, loader)
        if refresh_loader is None or (app.state.snapshot and app.state.snapshot.info.mode == "replay"):
            yield
            return
        schedule_check(app)
        if cloud:
            app.state.refresh_lock = asyncio.Lock()
            yield
            return
        async with asyncio.TaskGroup() as tasks:
            worker = tasks.create_task(refresh(app))
            try:
                yield
            finally:
                worker.cancel()

    app = FastAPI(title="One Piece matchup forecasts", lifespan=lifespan,
                  openapi_url=None if cloud else "/openapi.json")

    async def ready():
        # Cloud Run can suspend CPU between requests. The first visitor after
        # a deadline waits for one shared refresh, even after a long idle period.
        if cloud and app.state.due is not None:
            async with app.state.refresh_lock:
                if datetime.now(UTC) >= app.state.due:
                    await update(app, refresh_loader)
                    schedule_check(app)
        snapshot = app.state.snapshot
        if snapshot is None:
            raise HTTPException(503, app.state.load_error)
        if snapshot.info.mode == "live" and snapshot.info.as_of != datetime.now(UTC).date():
            message = app.state.load_error or "Updating the match history and selected model for the new day."
            raise HTTPException(503, message)
        return snapshot

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(Path(__file__).with_name("index.html"))

    @app.get("/health")
    def health(snapshot=Depends(ready)) -> SnapshotInfo:
        return snapshot.info

    @app.get("/leaders")
    def leaders(snapshot=Depends(ready)):
        ids = sorted(snapshot.history.games)
        return {"leaders": ids, "revision": snapshot.info.revision,
                "loaded_at": snapshot.info.loaded_at,
                "cards": {key: CARD_LABELS[key] for key in ids if key in CARD_LABELS}}

    @app.post("/predict")
    def forecast(pair: Matchup, snapshot=Depends(ready)) -> Forecast:
        try:
            return predict(snapshot, pair.leader_1, pair.leader_2, log_path)
        except UnknownLeader as error:
            raise HTTPException(422, str(error)) from None
        except Exception as error:
            logging.error("Forecast failed (%s)", type(error).__name__)
            raise HTTPException(503, "Could not calculate or save the forecast. Try again later.") from None

    return app


app = create_app()
replay = create_app(load_replay, Path("data/inference/replay.sqlite3"), refresh_loader=None)
