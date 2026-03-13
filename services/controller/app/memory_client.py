import os

import requests

MEMORY_API = os.environ["MEMORY_API"].rstrip("/")


def write_memory(namespace: str, content: str, metadata: dict | None = None):
    requests.post(
        f"{MEMORY_API}/memory/write",
        json={
            "namespace": namespace,
            "content": content,
            "metadata": metadata or {},
        },
        timeout=30,
    ).raise_for_status()


def search_memory(namespaces: list[str], query: str = "", limit: int = 5) -> list[dict]:
    resp = requests.post(
        f"{MEMORY_API}/memory/search",
        json={"namespaces": namespaces, "query": query, "limit": limit},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json().get("items", [])


def write_experience(
    scope: str,
    symptom: str,
    root_cause: str,
    fix: str,
    verification: str,
    tags: list[str],
):
    requests.post(
        f"{MEMORY_API}/experience/upsert",
        json={
            "scope": scope,
            "symptom": symptom,
            "root_cause": root_cause,
            "fix": fix,
            "verification": verification,
            "tags": tags,
        },
        timeout=30,
    ).raise_for_status()
