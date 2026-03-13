import os
import uuid

from fastapi import FastAPI
from minio import Minio
from pydantic import BaseModel
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, Filter, FieldCondition, MatchValue, PointStruct, VectorParams
from sqlalchemy import create_engine, text

DATABASE_URL = os.environ["DATABASE_URL"]
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

QDRANT_URL = os.environ["QDRANT_URL"]
qdrant = QdrantClient(url=QDRANT_URL)

MINIO_ENDPOINT = os.environ["MINIO_ENDPOINT"]
MINIO_ACCESS_KEY = os.environ["MINIO_ACCESS_KEY"]
MINIO_SECRET_KEY = os.environ["MINIO_SECRET_KEY"]
MINIO_BUCKET = os.environ["MINIO_BUCKET"]
minio_client = Minio(
    MINIO_ENDPOINT,
    access_key=MINIO_ACCESS_KEY,
    secret_key=MINIO_SECRET_KEY,
    secure=False,
)

app = FastAPI()


class MemoryWrite(BaseModel):
    namespace: str
    content: str
    metadata: dict = {}


class ExperienceUpsert(BaseModel):
    scope: str
    symptom: str
    root_cause: str = ""
    fix: str = ""
    verification: str = ""
    tags: list[str] = []


class MemorySearchRequest(BaseModel):
    namespaces: list[str]
    query: str = ""
    limit: int = 5


def fake_embed(text: str) -> list[float]:
    seed = abs(hash(text)) % 10_000_000
    return [((seed >> i) & 255) / 255.0 for i in range(8)]


@app.on_event("startup")
def startup():
    if not minio_client.bucket_exists(MINIO_BUCKET):
        minio_client.make_bucket(MINIO_BUCKET)

    collections = [c.name for c in qdrant.get_collections().collections]
    if "memory" not in collections:
        qdrant.create_collection(
            collection_name="memory",
            vectors_config=VectorParams(size=8, distance=Distance.COSINE),
        )


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/memory/write")
def memory_write(req: MemoryWrite):
    qdrant.upsert(
        collection_name="memory",
        points=[
            PointStruct(
                id=str(uuid.uuid4()),
                vector=fake_embed(req.content),
                payload={
                    "namespace": req.namespace,
                    "content": req.content,
                    "metadata": req.metadata,
                },
            )
        ],
    )
    return {"ok": True}


@app.post("/memory/search")
def memory_search(req: MemorySearchRequest):
    hits = []
    for namespace in req.namespaces:
        points, _ = qdrant.scroll(
            collection_name="memory",
            scroll_filter=Filter(
                must=[FieldCondition(key="namespace", match=MatchValue(value=namespace))]
            ),
            limit=req.limit,
            with_payload=True,
            with_vectors=False,
        )
        for point in points:
            payload = point.payload or {}
            hits.append(
                {
                    "namespace": payload.get("namespace"),
                    "content": payload.get("content"),
                    "metadata": payload.get("metadata", {}),
                }
            )
    return {"items": hits[: req.limit]}


@app.post("/experience/upsert")
def experience_upsert(req: ExperienceUpsert):
    with engine.begin() as conn:
        conn.execute(
            text("""
                insert into experience(scope, tags, symptom, root_cause, fix, verification)
                values (:scope, :tags, :symptom, :root_cause, :fix, :verification)
            """),
            {
                "scope": req.scope,
                "tags": req.tags,
                "symptom": req.symptom,
                "root_cause": req.root_cause,
                "fix": req.fix,
                "verification": req.verification,
            },
        )
    return {"ok": True}
