from __future__ import annotations

from typing import Any, Callable

from docker_client import (
    attached_networks,
    node_resources,
    parse_timestamp,
    recent_restart_count,
    summarize_task_states,
)
from schemas import Issue


Rule = Callable[[dict[str, Any]], Issue | None]


def detect_bridge_nf_issue(context: dict[str, Any]) -> Issue | None:
    service = context["service"]
    summary = context["summary"]
    tasks = context["tasks"]

    if summary.running_replicas != 0 or summary.desired_replicas == 0:
        return None

    network_markers = (
        "network sandbox join failed",
        "failed to create endpoint",
        "iptables",
        "network is unreachable",
        "cni",
        "bridge-nf-call-iptables",
    )

    pending_or_starting = []
    for task in tasks:
        status = task.get("Status") or {}
        state = status.get("State", "").lower()
        combined = " ".join(
            value.lower()
            for value in [status.get("Err", ""), status.get("Message", "")]
            if value
        )
        if state in {"pending", "starting"} or any(marker in combined for marker in network_markers):
            pending_or_starting.append(f"{task.get('ID', '')[:12]} {state}: {status.get('Err') or status.get('Message')}")

    if not pending_or_starting:
        return None

    return Issue(
        code="bridge-nf-call-iptables",
        title="Likely bridge netfilter kernel issue",
        severity="critical",
        explanation=(
            f"Service '{service.name}' has 0/{summary.desired_replicas} running replicas and recent tasks "
            "are stuck pending or starting with network setup failures."
        ),
        root_cause=(
            "The host may be missing the br_netfilter module or the "
            "net.bridge.bridge-nf-call-iptables sysctl required for overlay networking."
        ),
        fix_command=(
            "sudo modprobe br_netfilter && echo 'net.bridge.bridge-nf-call-iptables=1' "
            "| sudo tee -a /etc/sysctl.conf && sudo sysctl -p"
        ),
        investigate_command=f"docker service ps {service.name} --no-trunc",
        evidence=pending_or_starting[:5],
    )


def detect_restart_loop(context: dict[str, Any]) -> Issue | None:
    service = context["service"]
    tasks = context["tasks"]
    count = recent_restart_count(tasks, window_minutes=10)

    if count <= 3:
        return None

    evidence = []
    for task in tasks[:6]:
        status = task.get("Status") or {}
        state = status.get("State", "").lower()
        if state in {"failed", "shutdown", "rejected"}:
            exit_code = ((status.get("ContainerStatus") or {}).get("ExitCode"))
            suffix = f" exit={exit_code}" if exit_code is not None else ""
            evidence.append(
                f"{task.get('ID', '')[:12]} {state}{suffix}: {status.get('Err') or status.get('Message') or 'task restarted'}"
            )

    return Issue(
        code="restart-loop",
        title="Restart loop detected",
        severity="critical",
        explanation=(
            f"Service '{service.name}' has restarted more than 3 times in the last 10 minutes."
        ),
        root_cause=(
            "Common causes are missing environment variables, failing health checks, "
            "or the container being OOM-killed with exit code 137."
        ),
        fix_command=(
            f"docker service ps {service.name} --no-trunc && "
            f"docker service inspect {service.name} --pretty"
        ),
        investigate_command=f"docker inspect $(docker ps -aq --filter label=com.docker.swarm.service.name={service.name} | head -n 1)",
        evidence=evidence[:5],
    )


def detect_overlay_network_issue(context: dict[str, Any]) -> Issue | None:
    service = context["service"]
    network_details = context["network_details"]
    networks = attached_networks(service)

    if not networks:
        return None

    evidence: list[str] = []
    for network in network_details:
        driver = network.get("Driver")
        scope = network.get("Scope")
        peers = network.get("Peers") or []
        containers = network.get("Containers") or {}
        if driver != "overlay" or scope != "swarm":
            continue
        if not peers:
            evidence.append(f"{network.get('Name')} has no visible overlay peers")
        if not containers:
            evidence.append(f"{network.get('Name')} has no attached containers/tasks")

    task_state_counts = summarize_task_states(context["tasks"])
    if task_state_counts.get("running", 0) == 0 and not evidence:
        evidence.append("Overlay-attached service has no running tasks, which often accompanies swarm DNS/network partitioning.")

    if not evidence:
        return None

    primary_network = network_details[0].get("Name") if network_details else "<network>"
    return Issue(
        code="overlay-network",
        title="Possible overlay network or swarm DNS issue",
        severity="warning",
        explanation=(
            f"Service '{service.name}' is attached to overlay networking, but the network state looks incomplete."
        ),
        root_cause=(
            "Overlay networks can fail when nodes are partitioned, gossip is unhealthy, "
            "or swarm DNS cannot resolve peer services by name."
        ),
        fix_command=f"docker network inspect {primary_network}",
        investigate_command="docker node ls && docker network ls",
        evidence=evidence[:5],
    )


def detect_resource_constraint_issue(context: dict[str, Any]) -> Issue | None:
    service = context["service"]
    tasks = context["tasks"]
    spec = service.attrs.get("Spec", {})
    resources = spec.get("TaskTemplate", {}).get("Resources", {})
    reservations = resources.get("Reservations", {})
    limits = resources.get("Limits", {})
    placement = spec.get("TaskTemplate", {}).get("Placement", {})

    evidence = []
    markers = ("no suitable node", "insufficient", "constraint", "max replicas per node")
    for task in tasks:
        status = task.get("Status") or {}
        combined = " ".join([status.get("Err", ""), status.get("Message", "")]).lower()
        if any(marker in combined for marker in markers):
            evidence.append(f"{task.get('ID', '')[:12]}: {status.get('Err') or status.get('Message')}")

    if not evidence:
        return None

    node_lines = []
    for node in node_resources(context["nodes"]):
        node_lines.append(
            f"{node['hostname']} state={node['state']} availability={node['availability']} "
            f"cpu={node['cpus']:.1f} mem={node['memory_gb']:.1f}GiB"
        )

    reservation_cpu = reservations.get("NanoCPUs", 0) / 1_000_000_000
    reservation_mem = reservations.get("MemoryBytes", 0) / (1024 ** 3)
    limit_cpu = limits.get("NanoCPUs", 0) / 1_000_000_000
    limit_mem = limits.get("MemoryBytes", 0) / (1024 ** 3)
    constraint_text = ", ".join(placement.get("Constraints", []) or ["none"])

    return Issue(
        code="resource-constraint",
        title="Resource or placement constraint mismatch",
        severity="critical",
        explanation=(
            f"Service '{service.name}' has tasks rejected because the swarm cannot place them on a suitable node."
        ),
        root_cause=(
            "Node labels, availability, memory/CPU reservations, or max replica placement rules "
            "do not match current cluster capacity."
        ),
        fix_command=f"docker service inspect {service.name} --pretty && docker node ls",
        investigate_command=f"docker service ps {service.name} --no-trunc",
        evidence=evidence[:3]
        + [
            (
                f"reservations cpu={reservation_cpu:.2f} mem={reservation_mem:.2f}GiB; "
                f"limits cpu={limit_cpu:.2f} mem={limit_mem:.2f}GiB; constraints={constraint_text}"
            )
        ]
        + node_lines[:3],
    )


def detect_image_pull_failure(context: dict[str, Any]) -> Issue | None:
    service = context["service"]
    tasks = context["tasks"]
    evidence = []
    markers = ("pull access denied", "manifest unknown", "no such image", "requested access to the resource is denied")

    for task in tasks:
        status = task.get("Status") or {}
        combined = " ".join([status.get("Err", ""), status.get("Message", "")]).lower()
        if any(marker in combined for marker in markers):
            evidence.append(f"{task.get('ID', '')[:12]}: {status.get('Err') or status.get('Message')}")

    if not evidence:
        return None

    image = service.attrs.get("Spec", {}).get("TaskTemplate", {}).get("ContainerSpec", {}).get("Image", "")
    return Issue(
        code="image-pull-failure",
        title="Image pull or registry authentication failure",
        severity="critical",
        explanation=(
            f"Service '{service.name}' has tasks that cannot pull image '{image}'."
        ),
        root_cause=(
            "The image reference may be wrong, the tag may not exist, or worker nodes may not "
            "have registry credentials for the private repository."
        ),
        fix_command=f"docker service update --with-registry-auth --image {image} {service.name}",
        investigate_command=f"docker service ps {service.name} --no-trunc",
        evidence=evidence[:5],
    )


RULES: list[Rule] = [
    detect_bridge_nf_issue,
    detect_restart_loop,
    detect_overlay_network_issue,
    detect_resource_constraint_issue,
    detect_image_pull_failure,
]


def run_diagnostics(context: dict[str, Any]) -> list[Issue]:
    issues: list[Issue] = []
    for rule in RULES:
        issue = rule(context)
        if issue is not None:
            issues.append(issue)
    issues.sort(key=lambda item: (item.severity != "critical", item.title))
    return issues
