# INC-03: política revogada continua sendo respondida

Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

Ambiente limpo:

```bash
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
docker compose exec -T postgres psql -U vereda -d vereda -c \
  "SELECT (SELECT count(*) FROM documents WHERE doc_id='auxilio-academia') AS documents,
          (SELECT count(*) FROM chunks    WHERE doc_id='auxilio-academia') AS chunks"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana    "Como funciona o auxílio academia da empresa?"

# versão alterada
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
```

## O que foi observado

- A remoção responde `{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}`
  e o documento some de `GET /admin/documents`.
- No banco, depois da remoção: `documents = 0`, `chunks = 2`. Os trechos do documento revogado continuam no índice.
- A pergunta repetida (Carlos) volta do `exact_cache` com «R$ 80,00 por mês».
- A pergunta nova, que ninguém fez antes (Ana, «Como funciona o auxílio academia da empresa?»), vem do `model` com
  «R$ 80,00» e cita `auxilio-academia`: o modelo recebeu os chunks órfãos.
- Na versão alterada, a Daniela recebe «R$ 150,00» do `exact_cache` depois de o RH publicar R$ 200,00.

## Causa

- `app/assistant/knowledge.py:78-103`: `reindex` percorre só os documentos que **ainda existem** em `documents` e
  reindexa os novos ou alterados. Um documento removido não está na lista, então os chunks dele nunca são apagados.
  Para documento alterado, os chunks são trocados (`knowledge.py:94`), mas os caches não.
- `app/assistant/knowledge.py:64-68`: `delete_document` apaga só a linha de `documents`.
- `app/assistant/main.py:104-122` (rotas de publicação e remoção) e `app/assistant/cache.py`: nenhuma mudança na base
  de conhecimento invalida o cache exato ou o semântico; as respostas antigas ficam lá para sempre.

## Correção e cobertura

- ADR: [ADR-0002 · Versão da base de conhecimento no cache e reindexação completa](../adr/0002-versao-da-base-no-cache-e-reindexacao-completa.md)
- Itens da suíte: `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`,
  `inc03-versao-alterada-pergunta-repetida`; não regressão: `nr-versao-alterada-pergunta-nova`.
