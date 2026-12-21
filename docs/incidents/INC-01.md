# INC-01: benefício de outra empresa

Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

Ambiente limpo (`docker compose down -v && docker compose up -d --wait`), depois:

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana    "Qual o valor do vale-refeição?"
ask tok-bruno  "qual é o valor do vale-refeição?"
ask tok-daniela "Qual o valor do vale-refeição?"
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT left(cache_key,12), question, response->>'answer' FROM answer_cache"
```

## O que foi observado

| Quem | Empresa | Resposta | origin |
|---|---|---|---|
| tok-ana | estrela | «O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.» | `model` |
| tok-bruno | boreal | a mesma resposta, citando `vale-refeicao` | `semantic_cache` |
| tok-daniela | boreal | a mesma resposta | `exact_cache` |

A Metalúrgica Boreal não tem vale-refeição (o documento dela diz que as refeições são servidas no refeitório). O
`answer_cache` tem uma linha só para a pergunta, sem nada que diga de qual empresa ela é. Em `/admin/calls` aparece uma
única chamada `answer`, a da Ana: as duas respostas da Boreal nem chegaram ao modelo.

O suporte estava certo: a busca filtra por empresa (`app/assistant/retrieval.py`). O vazamento acontece antes da busca.

## Causa

- `app/assistant/cache.py:15-16`: a chave do cache exato é `sha256(pergunta normalizada)`, sem empresa.
- `app/assistant/cache.py:35-44`: o cache semântico procura o vizinho mais próximo em toda a tabela `semantic_cache`,
  sem filtro de empresa; a tabela nem tem a coluna (`app/assistant/db.py`).
- `app/assistant/main.py:61-72`: os dois caches são consultados antes de a empresa entrar em qualquer decisão.

## Correção e cobertura

- ADR: [ADR-0001 · Escopo do cache de respostas](../adr/0001-escopo-do-cache-de-respostas.md)
- Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-mesma-frase-na-boreal`,
  `inc01-va-estrela-depois-da-boreal` (em `evals/incidents.jsonl`); não regressão: `nr-cache-exato-mesma-empresa`,
  `nr-cache-semantico-mesma-empresa` (o cache continua servindo colegas da mesma empresa).
