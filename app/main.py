from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.adapters.browser import stop_all_observers
from app.api.executions import router as executions_router
from app.api.workflows import router as workflows_router
from app.api.teaching import router as teaching_router
from app.api.workflow_learning import router as workflow_learning_router
from app.config import settings
from app.database import check_database, initialize_database
from app.services.workflow_execution_service import stop_all_executions


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize_database()
    try:
        yield
    finally:
        await stop_all_observers()
        stop_all_executions()


app = FastAPI(title="TaskMind API", version="0.1.0", lifespan=lifespan)
app.include_router(workflows_router)
app.include_router(teaching_router)
app.include_router(workflow_learning_router)
app.include_router(executions_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_origin_regex=settings.cors_origin_regex,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    check_database()
    return {"status": "ok", "service": "taskmind-api", "database": "connected"}


@app.exception_handler(Exception)
async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
    # Avoid leaking database details or configuration in API responses.
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})
