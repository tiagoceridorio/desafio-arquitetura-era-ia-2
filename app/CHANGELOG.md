# Changelog do assistente

## 2026-12-21
- Cache de respostas limitado à empresa e à versão da base de conhecimento; resposta pessoal não usa cache (INC-01, INC-02).
- Reindexação remove documentos revogados e invalida os caches da empresa na mesma transação (INC-03).
- Data e hora atuais movidas para o fim do system prompt; o manual fixo volta a ser reaproveitado pelo cache de prompt do provider (INC-04).
- Publicação recusa documento com instrução dirigida ao assistente ou pedido de credencial; o contexto é limpo e a resposta só sai se vier dos documentos (INC-05).
- Traces pelo OpenTelemetry Collector, com um span por etapa e atributos `gen_ai`; conteúdo só em development; CPF e salário redigidos no Collector e fora do prompt quando não pedidos (INC-06).

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
