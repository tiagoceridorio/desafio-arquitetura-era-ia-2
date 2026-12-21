# 0001. Limitar cada resposta em cache à empresa e não cachear resposta pessoal

- Status: aceita
- Data: 2026-12-21
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O assistente tem dois caches de resposta: o exato (`answer_cache`, chave pela pergunta normalizada) e o semântico
(`semantic_cache`, vizinho mais próximo no pgvector com similaridade de pelo menos 0,92). Os dois foram criados para
cortar custo e latência, e funcionam: na v1, uma pergunta repetida não chama o modelo.

Mas a chave de ambos era só a pergunta. No INC-01, a Boreal recebeu o vale-refeição da Estrela (`semantic_cache` e
`exact_cache`), embora a busca de documentos filtre por empresa: o cache é consultado antes da busca. No INC-02, o
Carlos recebeu o saldo de férias da Ana, porque a resposta montada com os dados dela foi gravada como se fosse uma
resposta de política. Duas perguntas iguais podem ter respostas diferentes por dois motivos: a empresa (cada uma tem
as próprias políticas) e o colaborador (os dados dele).

Restrição do enunciado: os dois caches continuam existindo e servindo o que pode ser reaproveitado. Desligar o cache
resolve o vazamento e devolve o problema de custo.

## Opções consideradas

1. Desligar os caches. Resolve o vazamento, multiplica o custo e a latência; descartada pela restrição.
2. Pôr empresa e colaborador na chave de tudo. Fecha os dois incidentes, mas a resposta de política deixa de ser
   reaproveitada entre colegas da mesma empresa (o ganho do cache praticamente some) e a resposta pessoal ainda fica
   velha quando o RH muda o dado (o PATCH no hr-fake do INC-02 não seria visto).
3. Empresa no escopo de toda entrada (chave exata e filtro do semântico) e resposta pessoal fora do cache: nem lê nem
   grava quando a pergunta é pessoal.

## Decisão

Opção 3. O escopo de uma entrada de cache é a empresa (e a versão da base dela, ver [ADR-0002](0002-versao-da-base-no-cache-e-reindexacao-completa.md)):
a chave exata é `sha256(empresa, versão, pergunta normalizada)` e o semântico só procura entre as linhas da mesma
empresa e versão. Resposta montada com dados do colaborador não é reaproveitável por ninguém: a decisão de cache é
tomada **antes** da consulta, com a mesma detecção que decide buscar os dados no hr-fake (`hr.is_personal`). Assim, a
mesma regra que põe dado pessoal no prompt tira a resposta do cache, e a resposta pessoal sempre reflete o sistema de
RH, que é a fonte de verdade.

A empresa vem do header `X-Tenant-Id`, que a borda preenche a partir do token; o colaborador nunca entra na chave.

## Consequências

- Melhor: as perguntas de política continuam vindo do cache para colegas da mesma empresa (itens de não regressão
  `nr-cache-exato-mesma-empresa` e `nr-cache-semantico-mesma-empresa`); a pergunta pessoal sempre lê o hr-fake.
- Pior: toda pergunta pessoal paga embedding, busca e uma chamada ao modelo. Com o prefixo do prompt no cache do
  provider ([ADR-0003](0003-prefixo-estavel-do-prompt.md)), essa chamada custa cerca de um terço da v1.
- A detecção de pergunta pessoal continua por palavras (`eu`, `meu`...), herdada da v1. Uma pergunta pessoal escrita
  sem pronome não busca dados do colaborador, então também não carrega dado pessoal para o cache: o erro possível é
  de resposta incompleta, não de vazamento.
- O cache semântico sempre roda dentro de uma empresa: a similaridade de 0,92 deixa de cruzar políticas de clientes
  diferentes.
- O span `cache.lookup` registra `app.cache.result` (`exact_hit`, `semantic_hit`, `miss` ou `bypass_personal`), para
  o suporte ver por que uma resposta veio ou não do cache.

## Evidência

- Suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-mesma-frase-na-boreal`, `inc01-va-estrela-depois-da-boreal`,
  `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-daniela-depois-do-bruno`
  (FAIL na baseline, PASS agora), e os dois itens `nr-cache-*` (PASS nas duas).
- Código: `app/assistant/cache.py` (`exact_key`, filtro `WHERE tenant_id = %s AND kb_version = %s`) e
  `app/assistant/main.py` (`answer_question`: `personal` decidido antes do cache).
- Manual: `ask tok-ana "Qual o valor do vale-refeição?"` e depois `ask tok-bruno "qual é o valor do vale-refeição?"`;
  a segunda resposta vem com `origin: model` e fala do refeitório da Boreal.
