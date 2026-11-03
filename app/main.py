"""ObsidianSurveilance application entry point."""

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.api.routes import router
from app.config import settings

app = FastAPI(title=settings.app_name, version="0.1.0")

app.include_router(router)

# Mount the dashboard (served from app/dashboard).
try:
    app.mount("/dashboard", StaticFiles(directory="app/dashboard", html=True), name="dashboard")
except RuntimeError:
    # Directory may not exist yet in some layouts; dashboard is optional.
    pass


@app.get("/health", tags=["health"])
def health():
    return {"status": "ok", "service": settings.app_name}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=settings.debug)
