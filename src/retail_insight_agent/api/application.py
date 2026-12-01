from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from ..delivery.models import Artifact, DeliveryIssue
from .models import (
    ChatInput,
    ChatResponse,
    HistoryItem,
    ReportInput,
    SessionCreated,
    SessionRenameInput,
    SessionSummary,
)
from .sessions import Sessions

Token = Annotated[str, Header(alias="X-Session-Token", max_length=128)]
HTTP_CODES = {
    "session_not_found": 404,
    "request_not_found": 404,
    "artifact_not_found": 404,
    "session_busy": 409,
    "session_capacity": 429,
    "rate_limited": 429,
    "concurrency_limit": 429,
    "session_delete_failed": 500,
    "artifact_capacity": 429,
    "coordinator_unavailable": 503,
    "no_report_source": 409,
    "report_too_large": 413,
    "report_failed": 500,
}


def create_app(runtime, *, resolve_follow_up=None):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with runtime() as bundle:
            extra = {}
            if len(bundle) == 3:
                agent, artifact_store, make_chart = bundle
            else:
                agent, artifact_store, make_chart, extra = bundle
            app.state.artifacts = artifact_store
            app.state.dashboard = extra.get("dashboard")
            app.state.sessions = Sessions(
                agent,
                make_chart,
                max_workers=extra.get("max_workers", 1),
                resolve_follow_up=resolve_follow_up,
                store=extra.get("session_store"),
                coordinator=extra.get("coordinator"),
            )
            try:
                yield
            finally:
                app.state.sessions.close()

    app = FastAPI(title="RetailInsight", lifespan=lifespan)

    @app.exception_handler(DeliveryIssue)
    async def delivery_error(request: Request, error: DeliveryIssue):
        headers = (
            {"Retry-After": str(error.retry_after)}
            if getattr(error, "retry_after", None) is not None
            else None
        )
        return JSONResponse(
            status_code=HTTP_CODES.get(error.code, 400),
            content={"error": {"code": error.code, "message": str(error)}},
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "invalid_request", "message": "请求格式无效。"}},
        )

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/runtime")
    def runtime_status():
        return {
            "planner_mode": "llm" if app.state.sessions.agent.uses_model else "local",
            "distributed_coordinator": "redis"
            if app.state.sessions.coordinator is not None
            else "local",
        }

    @app.get("/dashboard")
    def dashboard():
        data = app.state.dashboard
        return data() if callable(data) else (data or {"status": "empty"})

    @app.get("/sessions", response_model=list[SessionSummary])
    def list_sessions():
        return app.state.sessions.list_saved()

    @app.post("/sessions", response_model=SessionCreated, status_code=201)
    def create_session():
        return app.state.sessions.create()

    @app.patch("/sessions/{session_id}", status_code=204)
    def rename_session(
        session_id: str, body: SessionRenameInput, x_session_token: Token
    ):
        app.state.sessions.rename(session_id, x_session_token, body.title)
        return Response(status_code=204)

    @app.delete("/sessions/{session_id}", status_code=204)
    def delete_session(session_id: str, x_session_token: Token):
        app.state.sessions.delete(session_id, x_session_token)
        return Response(status_code=204)

    @app.post("/chat", response_model=ChatResponse, status_code=202)
    def chat(body: ChatInput, x_session_token: Token):
        return app.state.sessions.start(body.session_id, x_session_token, body.message)

    @app.get("/sessions/{session_id}/history", response_model=list[HistoryItem])
    def history(session_id: str, x_session_token: Token):
        return app.state.sessions.history(session_id, x_session_token)

    @app.get(
        "/sessions/{session_id}/requests/{request_id}", response_model=ChatResponse
    )
    def get_request(session_id: str, request_id: str, x_session_token: Token):
        return app.state.sessions.get(session_id, x_session_token, request_id)

    @app.post(
        "/sessions/{session_id}/reports", response_model=Artifact, status_code=201
    )
    def report(session_id: str, body: ReportInput, x_session_token: Token):
        data = app.state.sessions.report_source(
            session_id, x_session_token, body.request_id
        )
        artifact = app.state.artifacts.export(session_id, data, body.format)
        app.state.sessions.append_artifact(
            session_id, x_session_token, body.request_id, artifact
        )
        return artifact

    @app.get("/artifacts/{artifact_id}")
    def download(artifact_id: str, session_id: str, x_session_token: Token):
        app.state.sessions.authorize(session_id, x_session_token)
        artifact, content, mime = app.state.artifacts.read(session_id, artifact_id)
        return Response(
            content,
            media_type=mime,
            headers={
                "Content-Disposition": f'attachment; filename="{artifact.filename}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return app
