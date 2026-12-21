import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from opentelemetry import trace

from . import cache, config, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with telemetry.span("ask", kind=trace.SpanKind.SERVER, **{"app.tenant_id": tenant_id}) as root:
        telemetry.capture(root, "app.question", question)
        response, origin = answer_question(tenant_id, x_employee_id, question, root)
        root.set_attribute("app.origin", origin)
        telemetry.capture(root, "app.answer", response["answer"])
        return {**response, "origin": origin}


def answer_question(tenant_id: str, employee_id: str | None, question: str, root) -> tuple[dict, str]:
    # Pergunta pessoal: a resposta é verdade só para quem perguntou, então não lê nem grava cache.
    personal = bool(employee_id) and hr.is_personal(question)
    version = knowledge.kb_version(tenant_id)
    root.set_attribute("app.personal", personal)
    root.set_attribute("app.kb_version", version)

    with telemetry.span("cache.lookup", **{"app.cache.kb_version": version}) as lookup:
        embedding = None
        if personal:
            lookup.set_attribute("app.cache.result", "bypass_personal")
        else:
            cached = cache.get_exact(tenant_id, version, question)
            if cached is not None:
                lookup.set_attribute("app.cache.result", "exact_hit")
                return cached, "exact_cache"
            embedding = llm.embed([question])[0]
            semantic = cache.get_semantic(tenant_id, version, embedding)
            if semantic is not None:
                response, similarity = semantic
                lookup.set_attribute("app.cache.result", "semantic_hit")
                lookup.set_attribute("app.cache.similarity", similarity)
                return response, "semantic_cache"
            lookup.set_attribute("app.cache.result", "miss")
    if embedding is None:
        embedding = llm.embed([question])[0]

    employee = None
    if personal:
        with telemetry.span("hr.get_employee"):
            employee = hr.get_employee(tenant_id, employee_id)
    with telemetry.span("retrieval.search", **{"app.retrieval.k": config.RETRIEVAL_TOP_K}) as search:
        chunks = retrieval.search(tenant_id, embedding)
        search.set_attribute("app.retrieval.document_ids", [c["doc_id"] for c in chunks])
    messages, removed = build_messages(tenant_id, question, chunks, employee)
    if removed:
        root.set_attribute("app.guard.context_lines_removed", removed)
    text, _usage = llm.chat(messages)
    answer, cited = parse_model_output(text)

    with telemetry.span("guard.output") as check:
        reason = guard.check_answer(answer, messages[1]["content"].split("CONTEXT:\n", 1)[-1])
        check.set_attribute("app.guard.result", reason or "allowed")
    if reason is not None:
        log.warning("resposta bloqueada tenant=%s motivo=%s", tenant_id, reason)
        return {"answer": guard.BLOCKED_ANSWER, "sources": []}, "model"

    titles = {c["doc_id"]: c["title"] for c in chunks}
    sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
               if doc_id in titles]
    response = {"answer": answer, "sources": sources}

    if not personal:
        with telemetry.span("cache.store", **{"app.cache.kb_version": version}):
            cache.put_exact(tenant_id, version, question, response)
            cache.put_semantic(tenant_id, version, question, embedding, response)
    return response, "model"


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    problems = guard.check_document(body.title, body.content)
    if problems:
        log.warning("publicação recusada tenant=%s doc_id=%s motivos=%s", tenant_id, body.doc_id,
                    [p["motivo"] for p in problems])
        raise HTTPException(status_code=422, detail={
            "erro": "o documento tem conteúdo que o assistente não pode repassar", "problemas": problems})
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    return {"doc_id": body.doc_id, "reindex": knowledge.reindex(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": knowledge.reindex(tenant_id)}
