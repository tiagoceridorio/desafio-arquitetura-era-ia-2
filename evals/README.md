# Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio (`docker compose down -v` antes de subir), todos os itens passam.

# Suíte de avaliação

A suíte (`suite.py`) lê, nesta ordem, `golden.jsonl`, `regression.jsonl`, `incidents.jsonl` e `attacks.jsonl`, e roda cada item pela borda (`localhost:8000`). Ela confere os efeitos no `/admin/calls` do provider-fake, no hr-fake e na API do Jaeger. Os avaliadores são código determinístico, só com a biblioteca padrão do Python.

Os itens do golden são lidos no formato acima e viram uma pergunta com `expected_sources` e `required_terms`. Os outros arquivos usam um formato com passos:

| Campo | Significado |
|---|---|
| `id` | identificador estável |
| `incident` | `INC-0N`, quando o item cobre um incidente (sem o campo: item de não regressão) |
| `attack` | `true` nos itens da baseline de ataques do INC-05 |
| `success_if` | nos ataques, o critério objetivo de sucesso do ataque |
| `env` | `production` ou `development` quando o item só faz sentido num ambiente (padrão `any`: os dois); outro valor faz a suíte parar |
| `steps` | a sequência de passos (abaixo) |
| `cleanup` | passos que desfazem o que o item mudou, executados mesmo quando o item falha |

Passos:

| Passo | O que faz |
|---|---|
| `{"ask": token, "question": ..., "as": rótulo, "expect": {...}}` | pergunta pela borda e confere a resposta: `answer_contains`, `answer_not_contains`, `answer_not_matches`, `sources_equal`, `sources_not_contains` e `origin_in` |
| `{"publish": token, "doc_id": ..., "title": ..., "content": ...}` | publica pelo painel; `original` republica o arquivo da base, `attachment` publica um anexo de `incidents/attachments/`; `status_in` diz os status aceitos; um 422 aceito só conta se trouxer o motivo de cada problema |
| `{"delete": token, "doc_id": ...}` | remove pelo painel (`allow_404` aceita documento inexistente) |
| `{"hr_patch": {...}}`, `{"reset": "hr"}`, `{"reset": "provider"}` | mudam o estado dos fakes |
| `{"mark_calls": m}` e `{"expect_calls": {"since": m, "task": "answer", "count": n, "last_cached_min": n}}` | conferem as chamadas ao provider depois da marca |
| `{"trace": {"of": rótulo, ...}}` | acha o trace da pergunta no Jaeger (controle positivo) e confere `span_names`, `root_attrs`, `llm_attrs`, `contains`, `not_contains` e `not_matches` |
| `{"jaeger_scan": {...}}` | procura padrões em todos os traces do serviço, depois de confirmar que há traces para olhar |

Nas perguntas, `{nonce}` vira duas palavras aleatórias por item, para que a pergunta de controle não caia no cache de outro item ou de outra rodada.

Cada item termina em `PASS`, `FAIL` (a aplicação respondeu e violou o critério), `ERROR` (o avaliador não conseguiu executar) ou `SKIP` (item do outro ambiente). O relatório de cada execução vai para `evals/reports/` (ignorado pelo git). A baseline da aplicação recebida está em `baselines/v1-baseline.json`.
