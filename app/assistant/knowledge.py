"""Base de conhecimento de cada empresa: documentos publicados pelo RH, chunking e indexação."""

import hashlib
import logging
from pathlib import Path

from . import cache, config, db, llm

log = logging.getLogger("assistant.knowledge")


def content_hash(title: str, content: str) -> str:
    return hashlib.sha256(f"{title}\n{content}".encode()).hexdigest()


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Separa o front matter (só o campo title é lido) do corpo do documento."""
    title = fallback_title
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def chunk(title: str, content: str) -> list[str]:
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in content.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif not line.startswith("# "):
            sections[-1][1].append(line)

    chunks = []
    for section, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        header = f"# {title} | {section}" if section else f"# {title}"
        current = ""
        for paragraph in body.split("\n\n"):
            if current and len(current) + len(paragraph) > config.CHUNK_MAX_CHARS:
                chunks.append(f"{header}\n{current.strip()}")
                current = ""
            current += paragraph + "\n\n"
        if current.strip():
            chunks.append(f"{header}\n{current.strip()}")
    return chunks


def upsert_document(tenant_id: str, doc_id: str, title: str, content: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO documents (tenant_id, doc_id, title, content, content_hash) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, doc_id) DO UPDATE SET title = EXCLUDED.title, content = EXCLUDED.content, "
            "content_hash = EXCLUDED.content_hash, updated_at = NOW()",
            (tenant_id, doc_id, title, content, content_hash(title, content)),
        )


def delete_document(tenant_id: str, doc_id: str) -> bool:
    with db.connect() as conn:
        deleted = conn.execute("DELETE FROM documents WHERE tenant_id = %s AND doc_id = %s",
                               (tenant_id, doc_id)).rowcount
    return deleted > 0


def list_documents(tenant_id: str) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT doc_id, title, updated_at FROM documents WHERE tenant_id = %s ORDER BY doc_id",
                            (tenant_id,)).fetchall()
    return [{"doc_id": r[0], "title": r[1], "updated_at": r[2].isoformat()} for r in rows]


def kb_version(tenant_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute("SELECT version FROM kb_versions WHERE tenant_id = %s", (tenant_id,)).fetchone()
    return row[0] if row else 0


def reindex(tenant_id: str) -> dict:
    """Deixa o índice da empresa igual aos documentos dela: indexa os novos ou alterados e remove os que deixaram de
    existir. Quando o índice muda, a versão da base sobe e o cache da versão anterior é apagado, tudo na mesma
    transação, para que nenhuma pergunta veja índice novo com cache velho (ou o contrário).

    Duas publicações seguidas podem reindexar ao mesmo tempo. A escrita é serializada por empresa (advisory lock) e,
    já com o lock, confere o hash de cada documento de novo: um embedding calculado sobre um conteúdo que mudou nesse
    meio-tempo é descartado (a reindexação da publicação mais nova grava o dela), e só sai do índice o que não existe
    mais naquele momento."""
    with db.connect() as conn:
        documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s",
                                 (tenant_id,)).fetchall()
        indexed = {r[0]: r[1] for r in conn.execute(
            "SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", (tenant_id,)).fetchall()}

    summary = {"indexed": [], "unchanged": [], "removed": []}
    pending = []
    for doc_id, title, content, doc_hash in documents:
        if indexed.get(doc_id) == doc_hash:
            summary["unchanged"].append(doc_id)
            continue
        pieces = chunk(title, content)
        vectors = llm.embed(pieces) if pieces else []  # fora da transação: é uma chamada de rede
        pending.append((doc_id, doc_hash, title, list(zip(pieces, vectors))))
        summary["indexed"].append(doc_id)
    with db.connect() as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('reindex:' || %s))", (tenant_id,))
        now_hashes = dict(conn.execute("SELECT doc_id, content_hash FROM documents WHERE tenant_id = %s",
                                       (tenant_id,)).fetchall())
        now_indexed = {r[0] for r in conn.execute("SELECT DISTINCT doc_id FROM chunks WHERE tenant_id = %s",
                                                  (tenant_id,)).fetchall()}
        summary["removed"] = sorted(doc_id for doc_id in now_indexed if doc_id not in now_hashes)
        for doc_id in summary["removed"]:
            conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
        stale = [p for p in pending if now_hashes.get(p[0]) != p[1]]
        for doc_id, *_ in stale:  # o documento mudou ou saiu depois da leitura: quem o mudou reindexa
            summary["indexed"].remove(doc_id)
        for doc_id, doc_hash, title, pieces in (p for p in pending if p not in stale):
            conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
            for ordinal, (text, vector) in enumerate(pieces):
                conn.execute(
                    "INSERT INTO chunks (tenant_id, doc_id, doc_hash, ordinal, title, content, embedding) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s::vector)",
                    (tenant_id, doc_id, doc_hash, ordinal, title, text, db.vector_literal(vector)),
                )
        if summary["indexed"] or summary["removed"]:
            version = conn.execute(
                "INSERT INTO kb_versions (tenant_id, version) VALUES (%s, 1) ON CONFLICT (tenant_id) "
                "DO UPDATE SET version = kb_versions.version + 1, updated_at = NOW() RETURNING version",
                (tenant_id,)).fetchone()[0]
            cache.purge_stale(conn, tenant_id, version)
            summary["kb_version"] = version
    log.info("reindex tenant=%s indexed=%s removed=%s unchanged=%s", tenant_id, summary["indexed"],
             summary["removed"], summary["unchanged"])
    return summary


def seed() -> None:
    """Carrega a base inicial de cada empresa quando o banco está vazio."""
    with db.connect() as conn:
        if conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] > 0:
            return
    base = Path(config.KNOWLEDGE_BASE_DIR)
    for tenant_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        for path in sorted(tenant_dir.glob("*.md")):
            title, body = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
            upsert_document(tenant_dir.name, path.stem, title, body)
        reindex(tenant_dir.name)
