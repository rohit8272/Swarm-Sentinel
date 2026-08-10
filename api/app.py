from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from diagnostics import run_diagnostics
from docker_client import (
    DockerAccessError,
    DockerSwarmClient,
    attached_networks,
    classify_service_status,
    desired_replicas,
    parse_timestamp,
    running_task_count,
)
from schemas import ApiError, HealthSummary, ServiceDetail, ServiceDiagnosis, ServiceSummary, TaskInfo


BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_DIR = BASE_DIR.parent / "dashboard"

app = FastAPI(title="Swarm Sentinel", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

if DASHBOARD_DIR.exists():
    app.mount("/static", StaticFiles(directory=DASHBOARD_DIR), name="static")


def get_docker_client() -> DockerSwarmClient:
    return DockerSwarmClient()


def raise_http_error(exc: DockerAccessError) -> None:
    raise HTTPException(status_code=exc.status_code, detail={"error": exc.error, "detail": exc.detail})


def build_service_summary(client: DockerSwarmClient, service) -> ServiceSummary:
    tasks = client.list_tasks(service.id)
    desired = desired_replicas(service)
    running = running_task_count(tasks)
    updated_at = parse_timestamp(service.attrs.get("UpdatedAt"))
    return ServiceSummary(
        name=service.name,
        image=service.attrs.get("Spec", {}).get("TaskTemplate", {}).get("ContainerSpec", {}).get("Image", "unknown"),
        desired_replicas=desired,
        running_replicas=running,
        status=classify_service_status(running, desired),
        last_update_time=updated_at.isoformat() if updated_at else service.attrs.get("UpdatedAt"),
    )


def build_task_info(task: dict, nodes_by_id: dict[str, str]) -> TaskInfo:
    status = task.get("Status") or {}
    container_status = status.get("ContainerStatus") or {}
    state = status.get("State", "unknown").lower()
    if state not in {"running", "failed", "shutdown", "pending", "starting", "complete"}:
        state = "unknown"
    return TaskInfo(
        id=task.get("ID", ""),
        name=task.get("Name", ""),
        node_id=task.get("NodeID"),
        node_name=nodes_by_id.get(task.get("NodeID", "")),
        desired_state=task.get("DesiredState", ""),
        current_state=status.get("State", ""),
        state=state,
        message=status.get("Message"),
        error=status.get("Err"),
        timestamp=status.get("Timestamp") or task.get("UpdatedAt"),
        container_id=container_status.get("ContainerID"),
        exit_code=container_status.get("ExitCode"),
    )


def diagnose_service(client: DockerSwarmClient, service_name: str, include_logs: bool = True) -> ServiceDiagnosis:
    service = client.get_service(service_name)
    summary = build_service_summary(client, service)
    tasks = client.list_tasks(service.id)
    nodes = client.list_nodes()
    nodes_by_id = {
        node.get("ID"): (node.get("Description") or {}).get("Hostname", "unknown")
        for node in nodes
    }

    network_details = []
    for network_ref in attached_networks(service):
        network_id = network_ref.get("Target")
        if not network_id:
            continue
        try:
            network_details.append(client.get_network(network_id))
        except DockerAccessError:
            continue

    context = {
        "service": service,
        "summary": summary,
        "tasks": tasks,
        "nodes": nodes,
        "nodes_by_id": nodes_by_id,
        "network_details": network_details,
    }
    issues = run_diagnostics(context)

    logs: list[str] = []
    if include_logs:
        for task in tasks:
            status = task.get("Status") or {}
            state = status.get("State", "").lower()
            container_id = (status.get("ContainerStatus") or {}).get("ContainerID")
            if state in {"failed", "shutdown", "rejected"} and container_id:
                logs = client.get_container_logs(container_id, tail=20)
                if logs:
                    break

    return ServiceDiagnosis(service=summary, issues=issues, logs=logs)


@app.exception_handler(DockerAccessError)
async def docker_access_error_handler(_, exc: DockerAccessError):
    return JSONResponse(
        status_code=exc.status_code,
        content=ApiError(error=exc.error, detail=exc.detail).model_dump(),
    )


@app.get("/", include_in_schema=False)
def serve_index():
    index_path = DASHBOARD_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Dashboard assets not found.")
    return FileResponse(index_path)


@app.get("/style.css", include_in_schema=False)
def serve_style():
    return FileResponse(DASHBOARD_DIR / "style.css")


@app.get("/dashboard.js", include_in_schema=False)
def serve_script():
    return FileResponse(DASHBOARD_DIR / "dashboard.js")


@app.get("/api/services", response_model=list[ServiceDetail], responses={400: {"model": ApiError}, 403: {"model": ApiError}, 503: {"model": ApiError}})
def list_services():
    try:
        client = get_docker_client()
        services = client.list_services()
    except DockerAccessError as exc:
        raise_http_error(exc)

    details: list[ServiceDetail] = []
    for service in services:
        summary = build_service_summary(client, service)
        diagnosis = diagnose_service(client, service.name, include_logs=False)
        details.append(
            ServiceDetail(
                **summary.model_dump(),
                networks=[network.get("Target", "") for network in attached_networks(service)],
                issue_count=len(diagnosis.issues),
            )
        )
    return details


@app.get("/api/services/{service_name}/tasks", response_model=list[TaskInfo], responses={404: {"model": ApiError}, 400: {"model": ApiError}, 403: {"model": ApiError}, 503: {"model": ApiError}})
def service_tasks(service_name: str):
    try:
        client = get_docker_client()
        service = client.get_service(service_name)
        tasks = client.list_tasks(service.id)
        nodes = client.list_nodes()
    except DockerAccessError as exc:
        raise_http_error(exc)

    nodes_by_id = {
        node.get("ID"): (node.get("Description") or {}).get("Hostname", "unknown")
        for node in nodes
    }
    return [build_task_info(task, nodes_by_id) for task in tasks]


@app.get("/api/services/{service_name}/diagnose", response_model=ServiceDiagnosis, responses={404: {"model": ApiError}, 400: {"model": ApiError}, 403: {"model": ApiError}, 503: {"model": ApiError}})
def service_diagnose(service_name: str):
    try:
        client = get_docker_client()
        return diagnose_service(client, service_name)
    except DockerAccessError as exc:
        raise_http_error(exc)


@app.get("/api/health-summary", response_model=HealthSummary, responses={400: {"model": ApiError}, 403: {"model": ApiError}, 503: {"model": ApiError}})
def health_summary():
    try:
        client = get_docker_client()
        services = client.list_services()
    except DockerAccessError as exc:
        raise_http_error(exc)

    summaries = [build_service_summary(client, service) for service in services]
    return HealthSummary(
        total_services=len(summaries),
        healthy=sum(1 for item in summaries if item.status == "healthy"),
        degraded=sum(1 for item in summaries if item.status == "degraded"),
        critical=sum(1 for item in summaries if item.status == "critical"),
    )


@app.post("/api/scan", response_model=list[ServiceDetail], responses={400: {"model": ApiError}, 403: {"model": ApiError}, 503: {"model": ApiError}})
def scan_now():
    return list_services()
