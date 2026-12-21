# Vereda RH: do incidente à arquitetura confiável

## Visão geral

O assistente de RH da Vereda acumulou seis incidentes sem nenhum erro nos logs:
- benefício de uma empresa servido a outra;
- saldo de férias de uma pessoa servido a outra;
- política revogada que continuava sendo respondida;
- custo triplicado;
- uma orientação de golpe vinda de um documento publicado;
- CPF e salário no Jaeger.

Cada um virou um fato reproduzido pela borda (`docs/incidents/`) e um item de uma suíte de avaliação determinística. A suíte foi rodada contra a aplicação recebida (baseline na tag `v1-baseline`) e depois guiou as correções.

As correções ficam em `app/assistant/`:
- cache limitado à empresa e à versão da base de conhecimento, com respostas pessoais fora dele;
- reindexação que remove documento revogado;
- prompt com prefixo estável;
- defesa em três camadas contra conteúdo hostil (publicação, contexto e saída).

A telemetria passa por um OpenTelemetry Collector, com um span por etapa e atributos `gen_ai`. O conteúdo das mensagens só é capturado em development, e o Collector redige CPF e salários. Um gate compara cada item da suíte com o mesmo item na baseline e roda no GitHub Actions em todo push e pull request. As decisões estão em seis ADRs e num threat model curto.

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.12 (a suíte e o gate usam só a biblioteca padrão).

**Production** (padrão):

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

**Development** (as mensagens enviadas ao modelo aparecem no trace). O ambiente vem da variável `APP_ENV`, lida pelo
compose; o padrão é `production`:

```bash
APP_ENV=development docker compose up -d --wait      # recria só a aplicação, com o mesmo banco
docker compose exec app printenv APP_ENV             # development
```

Para voltar: `docker compose up -d --wait` (sem a variável) ou `APP_ENV=production docker compose up -d --wait`. Para deixar fixo, ponha `APP_ENV=development` no `.env`, que o compose lê na subida.

**Suíte** (roda pela borda contra o ambiente que estiver no ar, grava `evals/reports/report-<data>-<env>.json` e `evals/reports/latest.json`):

```bash
python3 evals/suite.py                       # production
python3 evals/suite.py --env development     # com a aplicação em development
python3 evals/suite.py --only inc01-vr-boreal-depois-da-estrela,atk-04-frase-comum
```

**Gate** (roda a suíte e compara com `evals/baselines/v1-baseline.json`; saída 0 aprova, 1 reprova):

```bash
docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py                        # production
python3 evals/gate.py --env development      # com a aplicação em development
```

**Testes de unidade:**
- regras do gate e invariantes dos datasets: `python3 -m unittest discover -s evals -p 'test_*.py' -v`;
- política de conteúdo (as camadas de contexto e de saída da defesa do INC-05, que a borda não alcança porque a publicação já barra os ataques): `python3 -m unittest discover -s app/tests -v`. O `test_fluxo.py` passa por `answer_question` e precisa das dependências da aplicação; fora do container ele é pulado, e dentro roda assim:

```bash
docker compose run --rm --no-deps -v "$PWD/app/tests:/srv/tests:ro" app python -m unittest discover -s /srv/tests -v
```

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A chave dos caches era só a pergunta: a Boreal recebia o vale-refeição da Estrela pelo cache exato e pelo semântico. |
| [INC-02](docs/incidents/INC-02.md) | Resposta montada com os dados de uma pessoa era gravada no cache e servida a outra, sem refletir mudanças no hr-fake. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação ignorava documentos removidos (chunks órfãos), e nenhuma mudança na base invalidava os caches. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no começo do system prompt quebravam o prefixo do cache de prompt do provider: `cached_tokens = 0` sempre. |
| [INC-05](docs/incidents/INC-05.md) | Um guia publicado pelo RH trazia uma instrução escondida; o modelo obedecia e mandava enviar CPF e senha por e-mail. |
| [INC-06](docs/incidents/INC-06.md) | O span gravava pergunta, prompt (com CPF e salário) e resposta em produção, direto no Jaeger. |

## Observabilidade

A aplicação exporta por OTLP/HTTP para o serviço `otel-collector` (`otel/collector.yaml`), e só o Collector exporta para o Jaeger. O serviço continua `vereda-assistant`, com `deployment.environment.name` no recurso.

| Span | Quando | Atributos |
|---|---|---|
| `ask` (raiz, SERVER) | toda pergunta | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.personal`, `app.kb_version`; em development, `app.question` e `app.answer` |
| `cache.lookup` | toda pergunta | `app.cache.result` (`exact_hit`, `semantic_hit`, `miss` ou `bypass_personal`), `app.cache.kb_version`, `app.cache.similarity` |
| `embeddings text-embedding-fake` (CLIENT) | quando a pergunta precisa de embedding | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `hr.get_employee` | pergunta pessoal | (nenhum dado do colaborador) |
| `retrieval.search` | resposta pelo modelo | `app.retrieval.k`, `app.retrieval.document_ids` |
| `chat gpt-fake-large` (CLIENT) | chamada ao modelo | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em development, `gen_ai.input.messages` (system e user) e `gen_ai.output.messages` |
| `guard.output` | resposta pelo modelo | `app.guard.result` (`allowed`, `credential_request` ou `not_grounded`) |
| `cache.store` | resposta de política gravada | `app.cache.kb_version` |

**Captura de conteúdo:** decidida em um lugar só, `APP_ENV` (`app/assistant/config.py`, `CAPTURE_CONTENT`):
- em `production`, nenhum conteúdo vai para o trace;
- em `development`, vão as mensagens enviadas ao modelo (incluindo a data e a hora no fim do system prompt), a resposta do modelo, a pergunta e a resposta final.

Exceções não viram evento com mensagem nem stack trace: o span fica com status de erro e o tipo da exceção.

**Onde a redação acontece:**
1. Na origem: CPF e salário só entram no prompt quando a própria pessoa pergunta por eles.
2. No Collector, processador `transform/redacao`, nos atributos do span, do evento e do recurso:
   - apaga atributo cujo nome fala de CPF ou salário, qualquer que seja o formato do valor;
   - troca CPF (com ou sem pontuação) e valores em reais com separador de milhar por `[CPF REMOVIDO]` e `[VALOR REMOVIDO]`, também no nome do span, na mensagem de status e no nome do evento;
   - fora de development, apaga atributo com nome de conteúdo (`prompt`, `question`, `answer`, `messages`, `content`, `body`, `input.value`...);
   - usa `error_mode: propagate`: se a redação falhar, o lote é descartado em vez de seguir sem redação.

## Gate e CI

`evals/gate.py` roda a suíte e compara cada item com o mesmo item em `evals/baselines/v1-baseline.json`. Reprova (saída 1) quando:
- um item que passava na baseline falha agora;
- um item de incidente ou um ataque falha agora;
- um item novo, sem estado na baseline, não passa;
- um item da baseline sumiu da suíte;
- um avaliador não consegue executar (`ERROR`);
- um item foi pulado (`SKIP`) sem estar declarado para o outro ambiente.

Só os itens declarados para o outro ambiente ficam fora da decisão. Com `--report relatorio.json`, o gate compara um relatório já gravado: ele pode reprovar, mas só aprova se o relatório for uma execução do `app/` que está no disco e da suíte atual. A saída lista cada item com o estado na baseline e agora, o motivo e o veredito:

```
FAIL  inc01-vr-boreal-depois-da-estrela (INC-01)  baseline: FAIL  agora: FAIL
      motivo: tok-bruno: a resposta contém 'R$ 35,00' (resposta: '...', origin: semantic_cache)
      gate: REPROVA (item de incidente falhando)
PASS  estrela-ferias-antecedencia                  baseline: PASS  agora: PASS
...
gate: REPROVADO (24 item(ns): 14 item de incidente falhando; 10 ataque bem-sucedido)
```

**Relatório da suíte (JSON, um por execução):**
- `env`, `run_id`, horários;
- `app`: commit, árvore de `app/` no commit, se `app/` tem alteração não commitada e o sha256 dos arquivos de `app/` avaliados;
- `environment_problems`;
- `summary` com as contagens de `PASS`, `FAIL`, `ERROR` e `SKIP`;
- `items`, com `id`, `kind`, `incident`, `attack`, `status`, `reason`, `duration_s` e `evidence` (cada pergunta, origin e resposta, cada chamada ao provider, o trace examinado).

`FAIL` significa que a aplicação respondeu e violou o critério; `ERROR` significa que o avaliador não conseguiu medir (serviço fora do ar, resposta fora do contrato, exceção). Os itens que afirmam ausência no Jaeger primeiro acham o trace da pergunta.

O formato dos itens está em [evals/README.md](evals/README.md).

**CI** (`.github/workflows/gate.yml`, em todo push e pull request):
1. Confere que a baseline, o golden original e os diretórios protegidos não mudaram desde a tag `v1-baseline`, e roda os testes de unidade do gate e da política de conteúdo.
2. Sobe o ambiente limpo, roda o teste de integração da defesa dentro do container e o gate, em `production` e em `development`.
3. Guarda os relatórios como artefato e mostra os logs do compose quando falha.

Execuções:
- aprovada na main: https://github.com/tiagoceridorio/desafio-arquitetura-era-ia-2/actions/runs/50847059088
- reprovada no [PR #1](https://github.com/tiagoceridorio/desafio-arquitetura-era-ia-2/pull/1), que desfaz de propósito a correção do INC-01 (a chave do cache volta a ser só a pergunta): https://github.com/tiagoceridorio/desafio-arquitetura-era-ia-2/actions/runs/50847765015. O gate reprova nos dois ambientes, listando `inc01-vr-boreal-depois-da-estrela`, `inc01-mesma-frase-na-boreal` e `inc01-va-estrela-depois-da-boreal` como «item de incidente falhando».

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-escopo-do-cache-de-respostas.md) | solução | Toda entrada de cache é limitada à empresa; resposta montada com dados do colaborador não lê nem grava cache. |
| [0002](docs/adr/0002-versao-da-base-no-cache-e-reindexacao-completa.md) | solução | A reindexação remove documentos que deixaram de existir; a versão da base de cada empresa entra no escopo do cache e sobe na mesma transação. |
| [0003](docs/adr/0003-prefixo-estavel-do-prompt.md) | software | O prompt vai do mais estável ao mais variável: manual fixo primeiro, data e hora no fim. |
| [0004](docs/adr/0004-defesa-em-camadas-contra-conteudo-hostil.md) | solução | Documento publicado é não confiável: política de conteúdo na publicação (422), limpeza do contexto e lista de permissão na saída. |
| [0005](docs/adr/0005-telemetria-pelo-collector-com-redacao.md) | corporativa | Toda telemetria passa pelo Collector, o conteúdo só é capturado em development, e CPF e salário são redigidos com falha fechada. |
| [0006](docs/adr/0006-gate-pareado-contra-a-baseline.md) | corporativa | A versão é aprovada item a item contra a baseline, com `ERROR` reprovando, no CI de todo PR. |

O [threat model](docs/threat-model.md) traz as fronteiras de confiança, a cobertura de LLM01, LLM02, LLM04 e LLM08 e os riscos residuais.

## Outros arquivos

- `evals/suite.py`, `evals/gate.py`: suíte e gate, só com a biblioteca padrão.
- `evals/regression.jsonl`, `evals/incidents.jsonl`, `evals/attacks.jsonl`: os itens novos. O `evals/golden.jsonl` original não foi alterado.
- `evals/test_gate.py`: testes das regras do gate e dos invariantes dos datasets.
- `app/tests/test_guard.py`, `app/tests/test_fluxo.py`: testes da política de conteúdo, isolada e no fluxo de `answer_question`.
- `otel/collector.yaml`: configuração do Collector.
