from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .agent.service import recover_stale_runs
from .api.external import external_router
from .api.mcp_server import mcp_router
from .api.routes import router
from .config import get_settings
from .db import Base, SessionLocal, engine
from .services.skills import seed_builtin_skills


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if settings.auto_create_tables:
        Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        seed_builtin_skills(session)
    # 进程重启后，旧的 queued/running 任务不会再被 BackgroundTasks 执行。
    recover_stale_runs(settings)
    yield


def _cors_origins() -> list[str]:
    configured = [item.strip() for item in get_settings().cors_origins.split(",") if item.strip()]
    if configured:
        return configured
    # 本地开发默认值；部署到服务器时通过 CORS_ORIGINS 环境变量填写真实域名。
    return [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]


app = FastAPI(title="PPT Agent API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router, prefix="/api/v1")
app.include_router(external_router, prefix="/api/v1")
app.include_router(mcp_router)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
