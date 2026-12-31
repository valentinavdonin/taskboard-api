from collections.abc import Generator
from contextlib import asynccontextmanager
import logging
import time
import uuid

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .db import Base, build_engine, build_session_factory, session_generator
from .models import Project, Task, utc_now
from .schemas import (
    ProjectCreate,
    ProjectRead,
    SummaryResponse,
    TaskCreate,
    TaskListResponse,
    TaskPriority,
    TaskRead,
    TaskStatus,
    TaskUpdate,
)

logger = logging.getLogger("taskboard_api")


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    engine = build_engine(cfg.database_url)
    session_factory = build_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        Base.metadata.create_all(bind=engine)
        yield
        engine.dispose()

    app = FastAPI(
        title="Taskboard API",
        description="REST API for projects and tasks (FastAPI + SQLAlchemy 2.0 + Pydantic v2).",
        version=cfg.app_version,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    def get_db() -> Generator[Session, None, None]:
        yield from session_generator(session_factory)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        started = time.perf_counter()
        response: Response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers["X-Request-ID"] = req_id
        logger.info(
            "method=%s path=%s status=%d duration_ms=%.2f request_id=%s",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            req_id,
        )
        return response

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": cfg.app_version}

    @app.get("/readyz", tags=["ops"])
    def readyz(db: Session = Depends(get_db)) -> dict[str, str]:
        db.execute(text("SELECT 1"))
        return {"status": "ready"}

    @app.get("/api/v1/projects", response_model=list[ProjectRead], tags=["projects"])
    def list_projects(db: Session = Depends(get_db)) -> list[Project]:
        return list(db.scalars(select(Project).order_by(Project.id.asc())).all())

    @app.post(
        "/api/v1/projects",
        response_model=ProjectRead,
        status_code=status.HTTP_201_CREATED,
        tags=["projects"],
    )
    def create_project(payload: ProjectCreate, db: Session = Depends(get_db)) -> Project:
        project = Project(name=payload.name.strip(), description=payload.description.strip())
        db.add(project)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Project '{project.name}' already exists",
            ) from exc
        db.refresh(project)
        return project

    @app.delete(
        "/api/v1/projects/{project_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["projects"],
    )
    def delete_project(project_id: int, db: Session = Depends(get_db)) -> Response:
        project = db.get(Project, project_id)
        if not project:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        db.delete(project)
        db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/api/v1/tasks", response_model=TaskListResponse, tags=["tasks"])
    def list_tasks(
        project_id: int | None = Query(default=None, gt=0),
        task_status: TaskStatus | None = Query(default=None, alias="status"),
        priority: TaskPriority | None = Query(default=None),
        q: str | None = Query(default=None, max_length=120),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> TaskListResponse:
        stmt = select(Task)
        count_stmt = select(func.count()).select_from(Task)

        filters = []
        if project_id is not None:
            filters.append(Task.project_id == project_id)
        if task_status is not None:
            filters.append(Task.status == task_status.value)
        if priority is not None:
            filters.append(Task.priority == priority.value)
        if q and q.strip():
            pattern = f"%{q.strip()}%"
            filters.append(or_(Task.title.ilike(pattern), Task.description.ilike(pattern)))

        if filters:
            stmt = stmt.where(*filters)
            count_stmt = count_stmt.where(*filters)

        total = int(db.scalar(count_stmt) or 0)
        items = list(
            db.scalars(stmt.order_by(Task.updated_at.desc(), Task.id.desc()).limit(limit).offset(offset)).all()
        )
        return TaskListResponse(items=[TaskRead.model_validate(item) for item in items], total=total, limit=limit, offset=offset)

    @app.post(
        "/api/v1/tasks",
        response_model=TaskRead,
        status_code=status.HTTP_201_CREATED,
        tags=["tasks"],
    )
    def create_task(payload: TaskCreate, db: Session = Depends(get_db)) -> Task:
        if not db.get(Project, payload.project_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        task = Task(
            project_id=payload.project_id,
            title=payload.title.strip(),
            description=payload.description.strip(),
            status=payload.status.value,
            priority=payload.priority.value,
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        return task

    @app.get("/api/v1/tasks/{task_id}", response_model=TaskRead, tags=["tasks"])
    def get_task(task_id: int, db: Session = Depends(get_db)) -> Task:
        task = db.get(Task, task_id)
        if not task:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
        return task

    @app.patch("/api/v1/tasks/{task_id}", response_model=TaskRead, tags=["tasks"])
    def update_task(task_id: int, payload: TaskUpdate, db: Session = Depends(get_db)) -> Task:
        task = db.get(Task, task_id)
        if not task:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
        updates = payload.model_dump(exclude_unset=True)
        if "project_id" in updates and not db.get(Project, updates["project_id"]):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target project not found")
        for key, value in updates.items():
            if key in {"status", "priority"} and value is not None:
                setattr(task, key, value.value)
            elif key in {"title", "description"} and value is not None:
                setattr(task, key, value.strip())
            else:
                setattr(task, key, value)
        task.updated_at = utc_now()
        db.commit()
        db.refresh(task)
        return task

    @app.delete(
        "/api/v1/tasks/{task_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["tasks"],
    )
    def delete_task(task_id: int, db: Session = Depends(get_db)) -> Response:
        task = db.get(Task, task_id)
        if not task:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
        db.delete(task)
        db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/api/v1/summary", response_model=SummaryResponse, tags=["analytics"])
    def summary(db: Session = Depends(get_db)) -> SummaryResponse:
        total_projects = int(db.scalar(select(func.count()).select_from(Project)) or 0)
        total_tasks = int(db.scalar(select(func.count()).select_from(Task)) or 0)

        by_status = {s.value: 0 for s in TaskStatus}
        for key, cnt in db.execute(select(Task.status, func.count()).group_by(Task.status)).all():
            by_status[key] = int(cnt)

        by_priority = {p.value: 0 for p in TaskPriority}
        for key, cnt in db.execute(select(Task.priority, func.count()).group_by(Task.priority)).all():
            by_priority[key] = int(cnt)

        done_count = by_status.get(TaskStatus.DONE.value, 0)
        completion = round((done_count / total_tasks) * 100.0, 1) if total_tasks > 0 else 0.0
        return SummaryResponse(
            total_projects=total_projects,
            total_tasks=total_tasks,
            by_status=by_status,
            by_priority=by_priority,
            completion_percent=completion,
        )

    return app


app = create_app()
