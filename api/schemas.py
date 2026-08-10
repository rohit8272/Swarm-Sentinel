from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


ServiceStatus = Literal["healthy", "degraded", "critical"]
TaskState = Literal["running", "failed", "shutdown", "pending", "starting", "complete", "unknown"]
IssueSeverity = Literal["warning", "critical"]


class Issue(BaseModel):
    code: str
    title: str
    severity: IssueSeverity
    explanation: str
    root_cause: str
    fix_command: str
    investigate_command: str | None = None
    evidence: list[str] = Field(default_factory=list)


class TaskInfo(BaseModel):
    id: str
    name: str
    node_id: str | None = None
    node_name: str | None = None
    desired_state: str
    current_state: str
    state: TaskState
    message: str | None = None
    error: str | None = None
    timestamp: str | None = None
    container_id: str | None = None
    exit_code: int | None = None


class ServiceSummary(BaseModel):
    name: str
    image: str
    desired_replicas: int
    running_replicas: int
    status: ServiceStatus
    last_update_time: str | None = None


class ServiceDetail(ServiceSummary):
    networks: list[str] = Field(default_factory=list)
    issue_count: int = 0


class ServiceDiagnosis(BaseModel):
    service: ServiceSummary
    issues: list[Issue] = Field(default_factory=list)
    logs: list[str] = Field(default_factory=list)


class HealthSummary(BaseModel):
    total_services: int
    healthy: int
    degraded: int
    critical: int


class ApiError(BaseModel):
    error: str
    detail: str
