# 0002. Versionar a base de cada empresa no cache e reindexar removendo o que deixou de existir

- Status: aceita
- Data: 2026-12-21
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

Três coisas derivam de um documento publicado: os chunks no índice, as respostas no cache exato e as respostas no
cache semântico. No INC-03, o RH revogou o auxílio academia, a API respondeu sucesso e o documento sumiu da lista, mas
o colaborador continuou recebendo «R$ 80,00»: do `exact_cache` para a pergunta repetida, e do `model` para uma pergunta
nova, porque os dois chunks do documento continuavam no índice (`documents = 0`, `chunks = 2` depois da remoção). A
reindexação só percorria os documentos que ainda existem, e nada invalidava os caches. Na versão alterada (home office
de R$ 150,00 para R$ 200,00), o índice era atualizado, mas o cache seguia servindo o valor antigo.

## Opções consideradas

1. Apagar as entradas de cache da empresa quando a base muda. Simples, mas tem uma janela: uma pergunta que começou
   antes da troca e termina depois grava no cache a resposta calculada com o índice antigo, e ela fica lá.
2. Expirar o cache por tempo (TTL). Reduz o problema, não o resolve: durante o TTL a política revogada continua
   sendo respondida, que é exatamente o incidente.
3. Uma versão da base por empresa, no escopo de toda entrada de cache, que sobe na mesma transação que troca os
   chunks; a reindexação passa a remover os chunks de documento que não existe mais; as entradas das versões
   anteriores são apagadas na mesma transação.

## Decisão

Opção 3. `reindex(empresa)` deixa o índice igual aos documentos: indexa novos e alterados e remove os chunks de
documentos que deixaram de existir. Se o índice mudou, a versão da empresa (`kb_versions`) sobe e as entradas de cache
com versão diferente são apagadas, tudo numa transação. As chamadas de embedding acontecem antes da transação (são
rede); dentro dela só há escrita no banco.

Duas publicações seguidas podem reindexar ao mesmo tempo. A transação de escrita é serializada por empresa
(`pg_advisory_xact_lock`) e, já com o lock, relê o hash de cada documento: o embedding calculado sobre um conteúdo que
mudou nesse meio-tempo é descartado (a reindexação da publicação mais nova grava o dela), e só sai do índice o que não
existe mais naquele momento. Sem isso, a reindexação mais lenta gravaria por cima os trechos da versão anterior.

A versão na chave fecha a janela da opção 1: uma resposta gravada com a versão antiga, mesmo depois da troca, nunca é
encontrada por quem consulta com a versão nova. A limpeza é para não acumular lixo, não para garantir correção.

## Consequências

- Melhor: revogação e alteração valem na próxima pergunta, para pergunta repetida e para pergunta nova; nenhuma
  resposta sobrevive à mudança do documento que a gerou.
- Pior: qualquer publicação ou remoção zera o cache da empresa inteira, não só o das respostas que citavam o documento
  alterado. Com poucas publicações por dia, o custo é algumas chamadas ao modelo a mais logo depois de cada mudança.
  Se a frequência de publicação crescer, o próximo passo é versionar por documento e guardar as fontes de cada
  entrada.
- Publicar um documento idêntico ao atual não muda o índice, então não sobe a versão nem esvazia o cache.
- O banco criado pela v1 ganha as colunas novas por `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, e as entradas sem
  empresa são apagadas na subida. O avaliador sempre sobe com `down -v`, mas a aplicação não depende disso.

## Evidência

- Suíte: `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada-pergunta-repetida`
  (FAIL na baseline, PASS agora) e `nr-versao-alterada-pergunta-nova`.
- A resposta da remoção mostra o que mudou:
  `{"doc_id": "auxilio-academia", "reindex": {"indexed": [], "unchanged": [...], "removed": ["auxilio-academia"], "kb_version": 2}}`.
- No banco, depois da remoção: `SELECT count(*) FROM chunks WHERE doc_id = 'auxilio-academia'` devolve 0.
- Concorrência: 8 rodadas de três publicações simultâneas do mesmo documento terminaram, todas, com o hash dos trechos
  igual ao do documento corrente (`SELECT content_hash ... = ALL(SELECT doc_hash FROM chunks ...)` devolve `t`).
- Código: `app/assistant/knowledge.py` (`reindex`) e `app/assistant/cache.py` (`purge_stale`).
