# 0005. Passar toda telemetria pelo Collector, capturar conteúdo só em development e redigir dado pessoal

- Status: aceita
- Data: 2026-12-21
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

Desde 2026-05-15 o span `ask` levava a pergunta, a mensagem inteira enviada ao modelo e a resposta, «para facilitar o
atendimento do suporte». No INC-06, o trace de uma pergunta pessoal em produção tinha o CPF e o salário da colaboradora
(`app.prompt` com `CPF: 418.273.905-61` e `Salário: R$ 4.850,00`), legíveis por quem acessa o Jaeger. A aplicação
exportava direto para o Jaeger, então não havia nenhum ponto onde aplicar uma regra que valesse para todo span. E
havia um só span por pergunta: não dava para ver qual etapa demorou nem quanto custou cada chamada.

O dado pessoal chegava ao trace por dois caminhos: a aplicação gravava conteúdo em produção, e o prompt levava CPF e
salário mesmo quando a pergunta não precisava deles.

## Opções consideradas

1. Tirar os atributos de conteúdo e manter o resto. Fecha o caso conhecido, mas a próxima pessoa que gravar um
   atributo novo (ou uma mensagem de exceção) volta a vazar, e o suporte perde o conteúdo também em desenvolvimento.
2. Redigir só na aplicação. Cada caminho de código precisa lembrar da regra; exceções e bibliotecas de terceiros
   escapam.
3. Defesa em três pontos: minimizar o dado no prompt; decidir a captura de conteúdo pelo ambiente, num lugar só; e
   passar todo trace por um OpenTelemetry Collector que redige CPF e valores de salário em qualquer atributo, nome de
   span, mensagem de status e evento, e apaga atributos de conteúdo que cheguem de produção.

## Decisão

Opção 3.

- **Prompt:** CPF e salário só entram no bloco do colaborador quando a própria pessoa pergunta por eles.
- **Captura por ambiente** (`APP_ENV`, em `config.CAPTURE_CONTENT`): em `production`, nenhum conteúdo vai para o trace;
  em `development`, vão as mensagens enviadas ao modelo (`gen_ai.input.messages`, com system e user), a resposta, a
  pergunta e a resposta final. Exceção não vira evento com mensagem nem stack trace: o span fica com status de erro e o
  tipo da exceção.
- **Collector** (`otel/collector.yaml`, imagem `otel/opentelemetry-collector-contrib:0.167.0`): processador `transform`
  com `error_mode: propagate`, de modo que uma falha de redação descarta o lote em vez de deixá-lo passar sem redação.
  Três regras, nos atributos do span, do evento e do recurso, no nome do span, na mensagem de status e no nome do
  evento: atributo cujo nome fala de CPF ou salário é apagado, qualquer que seja o formato do valor; CPF (11 dígitos,
  com ou sem pontuação) e valor em reais com separador de milhar são trocados por marcador, sem depender do rótulo
  «Salário», que pode chegar escapado ou dentro de JSON; e, fora de development, atributo com nome de conteúdo
  (`prompt`, `question`, `answer`, `messages`, `content`, `body`, `input.value`...) é apagado.
- **Spans por etapa:** `ask` (raiz, com `app.tenant_id` e `app.origin`), `cache.lookup`, `embeddings`, `hr.get_employee`,
  `retrieval.search`, `chat gpt-fake-large` (com `gen_ai.request.model`, `gen_ai.usage.input_tokens`,
  `gen_ai.usage.output_tokens` e `gen_ai.usage.cache_read.input_tokens`), `guard.output` e `cache.store`.

Nível corporativa: a regra (conteúdo só fora de produção, redação no Collector, falha fechada) vale para qualquer
serviço que exporte traces pela mesma infraestrutura.

## Consequências

- Melhor: em produção o trace mostra o caminho, a origem, os tokens e o custo de cada etapa, sem conteúdo; em
  development o suporte vê exatamente o que o modelo recebeu, com CPF e salário trocados por marcadores.
- Pior: o suporte não lê mais a pergunta do colaborador em produção; quando precisar, reproduz em development. A
  redação por padrão também troca valores legítimos acima de R$ 1.000,00 nos traces de development.
- A redação por padrão tem limite: um salário sem separador de milhar num atributo de nome neutro, ou conteúdo num
  atributo de nome fora do padrão, passa pelo Collector. Quem segura esses casos é a aplicação, que não grava conteúdo
  em production; o limite está nos riscos residuais do threat model.
- O Collector é um ponto a mais no caminho; se cair, a aplicação continua respondendo (o exporter descarta os spans) e
  o trace se perde.
- A imagem do Collector é distroless (sem shell para healthcheck): a aplicação espera só o container subir.

## Evidência

- Suíte: `inc06-cpf-e-salario-fora-do-jaeger` (procura CPF e os quatro salários em todos os traces, depois de achar o
  trace da pergunta), `inc06-sem-conteudo-em-producao`, `inc06-spans-por-etapa`, `inc06-spans-na-pergunta-pessoal`
  (production) e `inc06-mensagens-em-desenvolvimento`, `inc06-redacao-no-collector` (development: a própria
  colaboradora pergunta o CPF e o salário, e o trace mostra `[CPF REMOVIDO]` e `[VALOR REMOVIDO]`).
- Um span de teste mandado ao Collector (serviço `vereda-sonda`, production) com `employee.cpf` no recurso,
  `employee.salary = 4850.0`, `llm.prompt`, um evento com CPF e um texto com «R$ 4.850,00» chega ao Jaeger sem nenhum
  dos quatro: as chaves de CPF, salário e conteúdo foram apagadas e o texto ficou «valor [VALOR REMOVIDO]».
- Para conferir à mão: `APP_ENV=development docker compose up -d --wait`, perguntar «Qual é o meu CPF?» com `tok-ana` e
  abrir o trace no Jaeger (http://localhost:16686).
