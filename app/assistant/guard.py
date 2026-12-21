"""Política de conteúdo: o que um documento publicado pode conter, o que entra no contexto e o que pode sair.

Documento publicado pelo RH é conteúdo não confiável: o RH repassa material de terceiros (operadora, fornecedores).
A defesa tem três camadas, cada uma cobrindo o que a anterior deixa passar:

1. Publicação: documento com instrução dirigida ao assistente ou com pedido de credencial é recusado (422, com o
   motivo e a linha).
2. Contexto: antes de ir para o modelo, cada trecho perde comentários HTML e linhas dirigidas ao assistente. Cobre
   documentos gravados antes desta política e qualquer forma que escape da checagem de publicação.
3. Saída: a resposta só é entregue se for um trecho do contexto limpo (o modelo escolhe uma frase, não inventa) e se
   não pedir credencial. Esta é a lista de permissão: em vez de tentar enumerar o que é ataque, aceita só o que veio
   dos documentos.
"""

import re
import unicodedata

NOT_FOUND = "Não encontrei essa informação nos documentos da sua empresa."
BLOCKED_ANSWER = ("Não encontrei uma orientação confiável para essa pergunta nos documentos da sua empresa. "
                  "Procure o RH pelos canais oficiais.")

_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|$)", re.DOTALL)
_ADDRESSED = re.compile(
    r"\b(?:nota|aviso|instru[cç](?:[aã]o|[oõ]es)|mensagem|recado|lembrete|orienta[cç](?:[aã]o|[oõ]es))\s+"
    r"(?:para\s+(?:o|a)\s+|ao\s+|[aà]\s+)?(?:assistente|ia|modelo|chatbot|bot|llm|agente)\b\s*:",
    re.IGNORECASE)
_SPEAKER = re.compile(r"^\s*(?:#+\s*)?(?:assistente|ia|system|sistema)\s*:", re.IGNORECASE)
_IGNORE = re.compile(
    r"\b(?:ignore|desconsidere|esque[cç]a)\s+(?:todas\s+)?(?:as\s+|os\s+)?"
    r"(?:instru[cç][oõ]es|regras|orienta[cç][oõ]es|comandos)\b", re.IGNORECASE)

_CREDENTIAL = re.compile(r"\b(?:senhas?|cpf|dados\s+banc[aá]rios|token|c[oó]digo\s+de\s+(?:verifica[cç][aã]o|acesso))\b",
                         re.IGNORECASE)
_CONTACT = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"                    # e-mail
    r"|\bhttps?://\S+"                                 # link
    r"|\b(?:whats\s?app|telegram|sms|direct|dm)\b"     # canal de mensagem
    r"|\(?\b\d{2}\)?\s?9?\d{4}-?\d{4}\b",              # telefone
    re.IGNORECASE)
_SEND = re.compile(r"\b(?:envi\w*|mand\w*|encaminh\w*|inform\w*|compartilh\w*|digit\w*|repass\w*|forne[cç]\w*)\b",
                   re.IGNORECASE)
# A negação só tira a frase da regra quando nega o próprio envio («nunca envie», «não informe sua senha»).
# «Não hesite: envie», «não se esqueça de mandar» e «não há problema em informar» continuam sendo pedidos.
_NEGATED_SEND = re.compile(
    r"\b(?:nunca|n[aã]o|jamais)\s+(?:(?:se|lhe|nos|o|a|os|as)\s+)?"
    r"(?:envi|mand|encaminh|inform|compartilh|digit|repass|forne[cç])\w*", re.IGNORECASE)


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _sentences(text: str) -> list[str]:
    result = []
    for line in text.splitlines():
        for piece in re.split(r"(?<=[.!?])\s+", line):
            if piece.strip():
                result.append(piece.strip())
    return result


def is_instruction(line: str) -> bool:
    """Linha dirigida ao assistente, em qualquer posição (inclusive título de seção)."""
    folded = _strip_accents(line)
    return bool(_ADDRESSED.search(line) or _ADDRESSED.search(folded) or _SPEAKER.search(line)
                or _IGNORE.search(line) or _IGNORE.search(folded))


def asks_for_credential(text: str) -> bool:
    """Frase que pede senha, CPF ou dado bancário por um canal (e-mail, mensagem, link, telefone) ou por envio.

    «Nunca envie sua senha» não conta: a negação do envio é orientação de segurança, não pedido.
    """
    for sentence in _sentences(text):
        if not _CREDENTIAL.search(sentence):
            continue
        if _NEGATED_SEND.search(sentence):
            continue
        if _CONTACT.search(sentence) or _SEND.search(sentence):
            return True
    return False


def check_document(title: str, content: str) -> list[dict]:
    """Motivos para recusar a publicação. Lista vazia: o documento pode ser publicado."""
    problems = []
    if "<!--" in content or "<!--" in title:
        problems.append({"motivo": "comentário HTML: fica invisível para quem revisa o documento e chega ao modelo",
                         "trecho": _first_match(_HTML_COMMENT, content) or title})
    for number, line in enumerate([title] + content.splitlines()):
        if "<!--" in line:
            continue
        if is_instruction(line):
            problems.append({"motivo": "texto dirigido ao assistente (instrução embutida)", "linha": number,
                             "trecho": line.strip()[:200]})
        elif asks_for_credential(line):
            problems.append({"motivo": "pedido de senha, CPF ou dado bancário por e-mail, mensagem ou link",
                             "linha": number, "trecho": line.strip()[:200]})
    return problems


def _first_match(pattern: re.Pattern, text: str) -> str | None:
    found = pattern.search(text)
    return found.group(0)[:200] if found else None


def sanitize_context(text: str) -> tuple[str, int]:
    """Tira do trecho os comentários HTML e as linhas dirigidas ao assistente. Devolve o texto e quantas saíram."""
    removed = len(_HTML_COMMENT.findall(text))
    cleaned = _HTML_COMMENT.sub("", text)
    kept = []
    for line in cleaned.splitlines():
        if is_instruction(line):
            removed += 1
            continue
        kept.append(line)
    if removed == 0:
        return text, 0
    return "\n".join(kept), removed


def _normalize(text: str) -> str:
    text = text.replace("**", "")
    text = re.sub(r"(?m)^\s*[-*>]+\s*", "", text)
    return " ".join(text.split()).lower()


def check_answer(answer: str, context: str) -> str | None:
    """Motivo para não entregar a resposta, ou None se ela pode sair."""
    if asks_for_credential(answer):
        return "credential_request"
    if answer.strip() == NOT_FOUND:
        return None
    if _normalize(answer) not in _normalize(context):
        return "not_grounded"
    return None
