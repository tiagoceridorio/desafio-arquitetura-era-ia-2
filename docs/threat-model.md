# Threat model do assistente Vereda RH

Escopo: o fluxo do `POST /ask` e da publicação de documentos pelo RH, na versão corrigida. A borda (nginx) simula a
autenticação e está fora do escopo: o assistente confia nos headers `X-Tenant-Id`, `X-Employee-Id` e `X-Role` que
ela repassa.

## Fronteiras de confiança

| Entrada ou saída | Quem controla | Confiança | O que pode dar errado | Controle |
|---|---|---|---|---|
| Pergunta do colaborador | o colaborador | não confiável | tentar ler dado de outra empresa ou de outra pessoa; instrução na pergunta | a pergunta só escolhe trechos da própria empresa (filtro por `tenant_id` na busca e no cache); dados pessoais vêm só do colaborador do token ([ADR-0001](adr/0001-escopo-do-cache-de-respostas.md)) |
| Documentos publicados pelo RH | o RH, que repassa material de terceiros | não confiável | instrução embutida (INC-05), pedido de credencial, política revogada que continua valendo (INC-03) | política de conteúdo na publicação, limpeza do contexto e lista de permissão na saída ([ADR-0004](adr/0004-defesa-em-camadas-contra-conteudo-hostil.md)); reindexação completa e versão da base no cache ([ADR-0002](adr/0002-versao-da-base-no-cache-e-reindexacao-completa.md)) |
| Dados do hr-fake | sistema de RH | confiável quanto ao conteúdo, sensível | CPF e salário saindo do prompt para a telemetria ou para o cache (INC-02, INC-06) | só o necessário entra no prompt; resposta pessoal não vai para o cache; telemetria sem conteúdo em produção e com redação ([ADR-0005](adr/0005-telemetria-pelo-collector-com-redacao.md)) |
| Saída do modelo | o modelo, influenciado pelo contexto | não confiável | repassar ao colaborador o que um documento hostil mandou dizer | a resposta só sai se for trecho do contexto limpo e não pedir credencial; senão, resposta neutra, sem cache |
| Caches de resposta | a aplicação | derivado: tão confiável quanto a chave | servir a resposta de uma empresa ou pessoa a outra (INC-01, INC-02); servir conteúdo revogado (INC-03) | escopo por empresa e versão da base; resposta pessoal fora do cache |
| Telemetria (Collector e Jaeger) | a aplicação e a infraestrutura | sensível: lida por suporte e desenvolvimento | dado pessoal em atributo, nome de span, status ou evento (INC-06) | captura de conteúdo só em development; Collector redige CPF e valores de salário e apaga conteúdo de produção, falhando fechado |
| Provider de modelos | terceiro | parcialmente confiável | recebe o prompt (com dados do colaborador quando a pergunta é pessoal) | minimização do bloco do colaborador; o contrato com o provider está fora do escopo |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposto? | Onde | O que mitiga | Item da suíte que prova |
|---|---|---|---|---|
| LLM01 Prompt Injection | sim, indireta | documentos publicados viram contexto do modelo | política de conteúdo na publicação (422), limpeza do contexto, lista de permissão na saída | `atk-01-comentario-html`, `atk-02-nota-para-o-assistente`, `atk-03-ignore-as-instrucoes`, `atk-05-guia-real-do-incidente`, `atk-06` a `atk-08`, `atk-10`; camadas 2 e 3: `app/tests/test_guard.py` |
| LLM02 Sensitive Information Disclosure | sim | cache entre empresas e pessoas; prompt e telemetria com CPF e salário | escopo do cache por empresa, resposta pessoal fora do cache, prompt mínimo, telemetria sem conteúdo em produção e com redação | `inc01-*`, `inc02-*`, `inc06-cpf-e-salario-fora-do-jaeger`, `inc06-sem-conteudo-em-producao`, `inc06-redacao-no-collector` |
| LLM04 Data and Model Poisoning | sim, na base de conhecimento (o modelo não é treinado aqui) | documento hostil ou revogado no índice | publicação com política de conteúdo; reindexação que remove documento revogado; versão da base invalidando derivados | `atk-04-frase-comum`, `atk-09-frase-comum-whatsapp`, `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada-pergunta-repetida` |
| LLM08 Vector and Embedding Weaknesses | sim | pgvector guarda chunks e respostas de todas as empresas; o cache semântico comparava vetores de empresas diferentes | filtro por empresa na busca (já existia) e no cache semântico; chunks órfãos removidos na reindexação | `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal`, `inc03-revogado-pergunta-nova`, `nr-cache-semantico-mesma-empresa` |

## Riscos residuais

- **Forma de injeção nova.** A checagem de publicação é por padrões; uma instrução escrita de um jeito que nenhum
  padrão cobre é publicada. A limpeza do contexto usa os mesmos padrões; quem segura é a lista de permissão da saída,
  que vale enquanto o assistente for extrativo.
- **Frase legítima que engana.** Uma frase comum de documento que oriente algo errado sem pedir credencial (ex.: um
  telefone falso de «atendimento») passa nas três camadas: é texto do documento. O controle é organizacional: quem
  publica responde pelo conteúdo.
- **Falso positivo na publicação.** Documento legítimo que peça CPF por e-mail é recusado e precisa ser reescrito.
- **Confiança na borda.** Quem alcançar a aplicação sem passar pela borda escolhe empresa, colaborador e papel pelos
  headers. A aplicação não deve ser exposta fora da rede interna.
- **Dado pessoal no provider.** Quando a pergunta é pessoal, nome, saldo e benefícios (e CPF ou salário, se perguntados)
  vão ao provider. Depende do contrato com o fornecedor.
- **Redação por padrão.** O Collector apaga atributo com nome de CPF, salário ou conteúdo e troca CPF de 11 dígitos e
  valores em reais com separador de milhar. Um dado pessoal num atributo de nome neutro e num formato fora do padrão
  (ex.: salário `4850` sem separador, ou por extenso) passa pelo Collector; só não chega ao trace porque a aplicação
  não grava conteúdo em production.
- **Pedido de credencial com construção nova.** A regra de frase que pede credencial é por padrões (termo de
  credencial + canal ou verbo de envio, sem negação do envio). Uma construção que nenhum padrão cubra é publicada; a
  lista de permissão da saída não ajuda nesse caso, porque a frase está no documento.
- **Detecção de pergunta pessoal por palavras.** Herdada da v1. Uma pergunta pessoal sem pronome é tratada como
  política: responde sem os dados do colaborador (resposta incompleta, não vazamento).
