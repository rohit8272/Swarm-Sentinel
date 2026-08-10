from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

import docker
from docker.errors import APIError, DockerException


class DockerAccessError(Exception):
    def __init__(self, error: str, detail: str, status_code: int = 503) -> None:
        super().__init__(detail)
        self.error = error
        self.detail = detail
        self.status_code = status_code


class DockerSwarmClient:
    def __init__(self) -> None:
        try:
            self.client = docker.from_env()
            self.api = self.client.api
            self.client.ping()
        except DockerException as exc:
            detail = str(exc)
            if "PermissionError" in detail or "permission denied" in detail.lower():
                raise DockerAccessError(
                    error="docker_permission_denied",
                    detail=(
                        "Docker socket access was denied. Ensure the user can read "
                        "/var/run/docker.sock or run via docker-compose with the socket mounted."
                    ),
                    status_code=403,
                ) from exc
            raise DockerAccessError(
                error="docker_unavailable",
                detail="Could not connect to the Docker daemon. Check that Docker is running.",
            ) from exc

    def ensure_swarm(self) -> dict[str, Any]:
        info = self.client.info()
        swarm = info.get("Swarm") or {}
        if swarm.get("LocalNodeState") != "active":
            raise DockerAccessError(
                error="swarm_inactive",
                detail="Docker is reachable, but this engine is not part of an active Swarm.",
                status_code=400,
            )
        return info

    def list_services(self) -> list[Any]:
        self.ensure_swarm()
        try:
            return self.client.services.list()
        except (DockerException, APIError) as exc:
            raise DockerAccessError("docker_api_error", f"Failed to list swarm services: {exc}") from exc

    def get_service(self, service_name: str) -> Any:
        self.ensure_swarm()
        try:
            services = self.client.services.list()
        except (DockerException, APIError) as exc:
            raise DockerAccessError("docker_api_error", f"Failed to list swarm services: {exc}") from exc
        for service in services:
            if service.name == service_name:
                return service
        raise DockerAccessError(
            error="service_not_found",
            detail=f"Service '{service_name}' was not found in the swarm.",
            status_code=404,
        )

    def list_tasks(self, service_id: str) -> list[dict[str, Any]]:
        self.ensure_swarm()
        try:
            tasks = self.api.tasks(filters={"service": service_id})
        except (DockerException, APIError) as exc:
            raise DockerAccessError("docker_api_error", f"Failed to inspect swarm tasks: {exc}") from exc
        tasks.sort(key=lambda item: item.get("UpdatedAt", item.get("CreatedAt", "")), reverse=True)
        return tasks

    def list_nodes(self) -> list[dict[str, Any]]:
        self.ensure_swarm()
        try:
            return self.api.nodes()
        except (DockerException, APIError) as exc:
            raise DockerAccessError("docker_api_error", f"Failed to inspect swarm nodes: {exc}") from exc

    def get_network(self, network_id: str) -> dict[str, Any]:
        self.ensure_swarm()
        try:
            return self.api.inspect_network(network_id)
        except (DockerException, APIError) as exc:
            raise DockerAccessError("docker_api_error", f"Failed to inspect network '{network_id}': {exc}") from exc

    def list_networks(self) -> list[dict[str, Any]]:
        self.ensure_swarm()
        try:
            return self.api.networks()
        except (DockerException, APIError) as exc:
            raise DockerAccessError("docker_api_error", f"Failed to list docker networks: {exc}") from exc

    def get_container_logs(self, container_id: str, tail: int = 20) -> list[str]:
        try:
            container = self.client.containers.get(container_id)
            output = container.logs(stdout=True, stderr=True, tail=tail)
        except (DockerException, APIError):
            return []
        decoded = output.decode("utf-8", errors="replace")
        return [line for line in decoded.splitlines() if line.strip()]


def parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def desired_replicas(service: Any) -> int:
    mode = service.attrs.get("Spec", {}).get("Mode", {})
    replicated = mode.get("Replicated")
    if replicated:
        return int(replicated.get("Replicas", 0))
    return 1


def attached_networks(service: Any) -> list[dict[str, Any]]:
    return service.attrs.get("Spec", {}).get("TaskTemplate", {}).get("Networks", []) or []


def running_task_count(tasks: list[dict[str, Any]]) -> int:
    total = 0
    for task in tasks:
        state = (task.get("Status") or {}).get("State", "").lower()
        desired = task.get("DesiredState", "").lower()
        if state == "running" and desired == "running":
            total += 1
    return total


def classify_service_status(running: int, desired: int) -> str:
    if desired == 0:
        return "healthy"
    if running == desired:
        return "healthy"
    if running == 0:
        return "critical"
    return "degraded"


def summarize_task_states(tasks: list[dict[str, Any]]) -> Counter:
    counter: Counter = Counter()
    for task in tasks:
        state = (task.get("Status") or {}).get("State", "unknown").lower()
        counter[state] += 1
    return counter


def recent_restart_count(tasks: list[dict[str, Any]], window_minutes: int = 10) -> int:
    threshold = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
    restarts = 0
    for task in tasks:
        status = task.get("Status") or {}
        state = status.get("State", "").lower()
        if state not in {"failed", "shutdown", "rejected"}:
            continue
        updated_at = parse_timestamp(task.get("UpdatedAt") or status.get("Timestamp"))
        if updated_at and updated_at >= threshold:
            restarts += 1
    return restarts


def node_resources(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for node in nodes:
        description = node.get("Description") or {}
        resources = description.get("Resources") or {}
        status = node.get("Status") or {}
        spec = node.get("Spec") or {}
        summaries.append(
            {
                "id": node.get("ID"),
                "hostname": description.get("Hostname", "unknown"),
                "availability": spec.get("Availability", "unknown"),
                "state": status.get("State", "unknown"),
                "cpus": resources.get("NanoCPUs", 0) / 1_000_000_000,
                "memory_gb": resources.get("MemoryBytes", 0) / (1024 ** 3),
            }
        )
    return summaries
