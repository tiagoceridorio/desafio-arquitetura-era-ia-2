"""Cache de respostas: exato (chave pela pergunta) e semântico (pgvector).

O escopo de toda entrada é a empresa e a versão da base de conhecimento dela: uma resposta só serve a outra pergunta
da mesma empresa, enquanto os documentos que a geraram não mudarem. Resposta montada com dados de um colaborador
não entra no cache (a decisão fica em main.py).
"""

import hashlib
import re

from psycopg.types.json import Jsonb

from . import config, db


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(tenant_id: str, kb_version: int, question: str) -> str:
    return hashlib.sha256(f"{tenant_id}\0{kb_version}\0{normalize(question)}".encode()).hexdigest()


def get_exact(tenant_id: str, kb_version: int, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s",
                           (exact_key(tenant_id, kb_version, question),)).fetchone()
    return row[0] if row else None


def put_exact(tenant_id: str, kb_version: int, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, kb_version, question, response) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(tenant_id, kb_version, question), tenant_id, kb_version, question, Jsonb(response)),
        )


def get_semantic(tenant_id: str, kb_version: int, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s AND kb_version = %s ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector, tenant_id, kb_version, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(tenant_id: str, kb_version: int, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO semantic_cache (tenant_id, kb_version, question, embedding, response) "
            "VALUES (%s, %s, %s, %s::vector, %s)",
            (tenant_id, kb_version, question, db.vector_literal(embedding), Jsonb(response)),
        )


def purge_stale(conn, tenant_id: str, current_version: int) -> None:
    """Apaga as entradas da empresa gravadas com versões anteriores. Roda na transação da reindexação."""
    conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s AND kb_version <> %s", (tenant_id, current_version))
    conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s AND kb_version <> %s", (tenant_id, current_version))
