"""
Operon Data Sources & Knowledge Retrieval Router
Enforces separation of Operon platform database from customer data sources.
Supports SQL databases (PostgreSQL/MySQL), Graph databases (Neo4j),
and Hybrid Knowledge Stores (BM25 + pgvector).
"""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.postgres.database import get_db
from database.postgres.models import DataSource, KnowledgeIndex
from api.routers.operon_auth import get_current_tenant_session
from services.secret_vault import encrypt_credentials
from services.external_db import (
    decrypt_connection_uri,
    normalize_connection_uri,
    redact_connection_uri,
    test_external_database,
)

router = APIRouter(prefix="/api/v1/datasources", tags=["Operon Data Sources"])


class ConnectDataSourceRequest(BaseModel):
    name: str
    source_type: str  # postgres, mysql, sqlite, neo4j, vector, hybrid
    connection_uri: Optional[str] = None
    allowlisted_tables: Optional[List[str]] = None
    allowlisted_schemas: Optional[List[str]] = None
    read_only: bool = True


class UpdateDataSourceRequest(BaseModel):
    name: Optional[str] = None
    source_type: Optional[str] = None
    connection_uri: Optional[str] = None
    allowlisted_tables: Optional[List[str]] = None
    allowlisted_schemas: Optional[List[str]] = None
    read_only: Optional[bool] = None


class KnowledgeIndexCreateRequest(BaseModel):
    name: str
    retrieval_mode: str = "hybrid"  # keyword, vector, hybrid
    agent_id: Optional[str] = None
    documents: Optional[List[Dict[str, Any]]] = None


def _serialize_data_source(s: DataSource) -> Dict[str, Any]:
    raw_uri = decrypt_connection_uri(s.connection_ref) if s.connection_ref else None
    return {
        "id": s.id,
        "name": s.name,
        "source_type": s.source_type,
        "status": s.status,
        "has_connection_uri": bool(s.connection_ref),
        "connection_preview": redact_connection_uri(raw_uri) if raw_uri else None,
        "schema_config": s.schema_config or {},
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }


@router.get("")
def list_data_sources(
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """List customer connected data sources."""
    org = session["organization"]
    sources = db.query(DataSource).filter(DataSource.organization_id == org.id).all()
    return [_serialize_data_source(s) for s in sources]


@router.post("", status_code=status.HTTP_201_CREATED)
def connect_data_source(
    req: ConnectDataSourceRequest,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Connect and encrypt a customer's external database or register data source metadata."""
    org = session["organization"]
    raw_uri = (req.connection_uri or "").strip() or None
    connection_ref = None
    source_status = "registered"
    discovered_tables: List[str] = []
    message = f"Data source '{req.name}' registered."

    if raw_uri:
        try:
            normalize_connection_uri(req.source_type, raw_uri)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        test_res = test_external_database(
            source_type=req.source_type,
            connection_uri=raw_uri,
            allowlisted_schemas=req.allowlisted_schemas,
            allowlisted_tables=req.allowlisted_tables,
        )
        if not test_res.get("success"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=test_res.get("message") or "Could not connect to external database.",
            )
        connection_ref = encrypt_credentials({"connection_uri": raw_uri})
        source_status = "connected"
        discovered_tables = test_res.get("discovered_tables") or []
        message = test_res.get("message") or f"Data source '{req.name}' connected."

    allowlisted_tables = req.allowlisted_tables or []
    schema_config = {
        "allowlisted_tables": allowlisted_tables,
        "allowlisted_schemas": req.allowlisted_schemas or [],
        "read_only": req.read_only,
        "discovered_tables": discovered_tables,
    }

    new_source = DataSource(
        organization_id=org.id,
        name=req.name,
        source_type=req.source_type,
        connection_ref=connection_ref,
        schema_config=schema_config,
        status=source_status,
    )
    db.add(new_source)
    db.commit()
    db.refresh(new_source)

    return {
        **_serialize_data_source(new_source),
        "discovered_tables": discovered_tables,
        "message": message,
    }


@router.post("/test")
def test_data_source(
    req: ConnectDataSourceRequest,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
):
    """Test external database connectivity and discover available tables."""
    return test_external_database(
        source_type=req.source_type,
        connection_uri=req.connection_uri or "",
        allowlisted_schemas=req.allowlisted_schemas,
        allowlisted_tables=req.allowlisted_tables,
    )


@router.post("/{source_id}/test")
def test_saved_data_source(
    source_id: str,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Test connectivity for a saved data source and refresh its status."""
    org = session["organization"]
    source = (
        db.query(DataSource)
        .filter(DataSource.id == source_id, DataSource.organization_id == org.id)
        .first()
    )
    if not source:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Data source not found")

    raw_uri = decrypt_connection_uri(source.connection_ref)
    cfg = source.schema_config or {}
    res = test_external_database(
        source_type=source.source_type,
        connection_uri=raw_uri or "",
        allowlisted_schemas=cfg.get("allowlisted_schemas"),
        allowlisted_tables=cfg.get("allowlisted_tables"),
    )
    source.status = "connected" if res.get("success") else "error"
    if res.get("success"):
        source.schema_config = {**cfg, "discovered_tables": res.get("discovered_tables") or []}
    db.commit()
    return res


@router.put("/{source_id}")
def update_data_source(
    source_id: str,
    req: UpdateDataSourceRequest,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Update a customer data source's configuration or connection URI."""
    org = session["organization"]
    source = (
        db.query(DataSource)
        .filter(DataSource.id == source_id, DataSource.organization_id == org.id)
        .first()
    )
    if not source:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Data source not found")

    if req.name is not None:
        source.name = req.name
    if req.source_type is not None:
        source.source_type = req.source_type

    cfg = dict(source.schema_config or {})
    if req.allowlisted_tables is not None:
        cfg["allowlisted_tables"] = req.allowlisted_tables
    if req.allowlisted_schemas is not None:
        cfg["allowlisted_schemas"] = req.allowlisted_schemas
    if req.read_only is not None:
        cfg["read_only"] = req.read_only

    if req.connection_uri is not None:
        raw_uri = req.connection_uri.strip()
        if raw_uri:
            try:
                normalize_connection_uri(source.source_type, raw_uri)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
            test_res = test_external_database(
                source_type=source.source_type,
                connection_uri=raw_uri,
                allowlisted_schemas=cfg.get("allowlisted_schemas"),
                allowlisted_tables=cfg.get("allowlisted_tables"),
            )
            if not test_res.get("success"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=test_res.get("message") or "Could not connect to external database.",
                )
            source.connection_ref = encrypt_credentials({"connection_uri": raw_uri})
            source.status = "connected"
            cfg["discovered_tables"] = test_res.get("discovered_tables") or []
        else:
            source.connection_ref = None
            source.status = "registered"

    source.schema_config = cfg
    db.commit()
    db.refresh(source)
    return _serialize_data_source(source)


@router.get("/knowledge")
def list_knowledge_indexes(
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """List knowledge retrieval indices for workspace."""
    org = session["organization"]
    indices = db.query(KnowledgeIndex).filter(KnowledgeIndex.organization_id == org.id).all()
    return [
        {
            "id": k.id,
            "name": k.name,
            "retrieval_mode": k.retrieval_mode,
            "doc_count": k.doc_count,
            "agent_id": k.agent_id,
            "config": {
                "size_kb": (k.config or {}).get("size_kb"),
                "documents": [
                    {"title": document.get("title")}
                    for document in (k.config or {}).get("documents", [])
                    if isinstance(document, dict) and document.get("title")
                ],
            },
            "created_at": k.created_at.isoformat() if k.created_at else None,
        }
        for k in indices
    ]


@router.post("/knowledge", status_code=status.HTTP_201_CREATED)
def create_knowledge_index(
    req: KnowledgeIndexCreateRequest,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Store user supplied knowledge documents for keyword retrieval."""
    org = session["organization"]
    doc_count = len(req.documents) if req.documents else 0

    new_index = KnowledgeIndex(
        organization_id=org.id,
        agent_id=req.agent_id,
        name=req.name,
        retrieval_mode="keyword",
        doc_count=doc_count,
        config={"documents": req.documents or [], "size_kb": round(sum(float(d.get("size_kb", 0) or 0) for d in (req.documents or [])), 1)},
    )
    db.add(new_index)
    db.commit()
    db.refresh(new_index)

    return {
        "id": new_index.id,
        "name": new_index.name,
        "retrieval_mode": new_index.retrieval_mode,
        "doc_count": new_index.doc_count,
        "message": "Knowledge base documents registered for keyword retrieval",
    }


@router.delete("/{source_id}")
def delete_data_source(
    source_id: str,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Delete a customer data source by ID."""
    org = session["organization"]
    source = (
        db.query(DataSource)
        .filter(DataSource.id == source_id)
        .filter(DataSource.organization_id == org.id)
        .first()
    )
    if not source:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Data source not found",
        )
    db.delete(source)
    db.commit()
    return {"message": f"Data source '{source.name}' successfully deleted", "id": source_id}


@router.delete("/knowledge/{index_id}")
def delete_knowledge_index(
    index_id: str,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Delete a knowledge index by ID."""
    org = session["organization"]
    index = (
        db.query(KnowledgeIndex)
        .filter(KnowledgeIndex.id == index_id)
        .filter(KnowledgeIndex.organization_id == org.id)
        .first()
    )
    if not index:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge base not found",
        )
    db.delete(index)
    db.commit()
    return {"message": f"Knowledge base '{index.name}' successfully deleted", "id": index_id}


class DocumentUploadPayload(BaseModel):
    name: str
    filename: Optional[str] = None
    file_type: Optional[str] = "document"
    content: Optional[str] = None
    file_size_kb: Optional[float] = None


@router.post("/upload")
def upload_document(
    payload: DocumentUploadPayload,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Upload documents and index into knowledge base with hybrid retrieval."""
    org = session["organization"]
    if not payload.content or not payload.content.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Document text is required for indexing.")
    document_count = 1

    new_index = KnowledgeIndex(
        organization_id=org.id,
        name=payload.name or payload.filename or "Uploaded Knowledge",
        retrieval_mode="keyword",
        doc_count=document_count,
        config={
            "filename": payload.filename,
            "type": payload.file_type or "document",
            "size_kb": payload.file_size_kb,
            "content": payload.content,
            "indexing_mode": "keyword",
        },
    )
    db.add(new_index)
    db.commit()
    db.refresh(new_index)

    return {
        "id": new_index.id,
        "name": new_index.name,
        "documents": document_count,
        "size": f"{payload.file_size_kb:.1f} KB" if payload.file_size_kb is not None else None,
        "status": "ready",
        "message": f"Text from '{payload.filename or payload.name}' was added to the knowledge base.",
    }


class QueryRetrievalRequest(BaseModel):
    query: str
    index_id: Optional[str] = None


@router.post("/query")
def test_retrieval_query(
    req: QueryRetrievalRequest,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """
    Truthful keyword retrieval query execution across current tenant's knowledge bases.
    Returns actual indexed documents with scores, or empty state if no matches.
    """
    org = session["organization"]
    q = req.query.strip().lower()
    if not q:
        return {"query": req.query, "results": []}

    index_query = db.query(KnowledgeIndex).filter(KnowledgeIndex.organization_id == org.id)
    if req.index_id:
        index_query = index_query.filter(KnowledgeIndex.id == req.index_id)
    indices = index_query.all()
    if not indices:
        return {
            "query": req.query,
            "results": [],
            "message": "No knowledge bases connected for this organization. Add documents to an agent knowledge base first.",
        }

    results = []
    terms = [word for word in q.split() if len(word) > 1]
    for idx in indices:
        config = idx.config or {}
        documents = config.get("documents") or []
        if config.get("content"):
            documents = [{"title": config.get("filename") or idx.name, "content": config["content"]}]
        for position, document in enumerate(documents):
            content = str(document.get("content") or "")
            matched = sum(1 for term in terms if term in content.lower())
            if not content or matched == 0:
                continue
            title = document.get("title") or config.get("filename") or idx.name
            results.append({
                "id": f"{idx.id}:{position}",
                "source": idx.name,
                "title": title,
                "score": round(matched / max(len(terms), 1), 3),
                "mode": "Keyword retrieval",
                "snippet": content[:500],
            })

    results.sort(key=lambda item: item["score"], reverse=True)

    return {
        "query": req.query,
        "results": results[:5],
    }

