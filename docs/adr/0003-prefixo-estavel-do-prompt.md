# 0003. Manter o início do prompt estável e pôr a data e a hora no fim

- Status: aceita
- Data: 2026-12-21
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O cache de prompt do provider funciona por prefixo: a partir de 1.024 tokens em comum com uma chamada dos últimos 5
minutos ao mesmo modelo, a parte repetida é cobrada a 10% do preço. O system prompt do assistente é um manual fixo de
cerca de 1.440 tokens, um prefixo que deveria ser reaproveitado em toda chamada.

Em 12/08 (`app/CHANGELOG.md`), a data e a hora atuais passaram a ser a primeira linha do system prompt. Desde então,
duas chamadas nunca têm prefixo em comum: na v1, duas perguntas seguidas vêm com `cached_tokens = 0` (1.643 e 1.645
tokens de entrada, cerca de US$ 0,0045 cada). O relato mostra o custo por dia indo de US$ 1,59 para US$ 5,43 na mesma
data, com o mesmo volume.

Restrição: o modelo continua recebendo a data e a hora atuais em toda chamada (feature de 12/08).

## Opções consideradas

1. Tirar a data do prompt. Recupera o cache e quebra a feature; descartada pela restrição.
2. Arredondar a data (só o dia) no começo do prompt. O prefixo passa a durar um dia, mas a feature perde a hora, e
   qualquer outro dado variável que alguém puser no começo volta a quebrar o cache.
3. Ordenar o prompt do mais estável para o mais variável: manual fixo primeiro, data e hora no fim do system prompt,
   depois a mensagem do usuário (pergunta e contexto).

## Decisão

Opção 3. `system_prompt()` devolve o manual seguido de `Data e hora atual: <agora>`. Tudo o que muda por chamada fica
depois dos ~1.440 tokens fixos. A regra vale para quem mexer no prompt: conteúdo variável nunca antes do conteúdo
fixo; o comentário em `prompt.py` registra isso ao lado do código.

## Consequências

- Melhor: a segunda chamada em diante lê 1.408 tokens do cache (os blocos de 128 tokens que cabem no prefixo comum) e
  custa cerca de US$ 0,0014, perto de um terço da v1. O modelo continua recebendo data e hora.
- Pior: nada no prompt garante sozinho que a regra será seguida; quem garante é o item da suíte, que reprova se a
  segunda chamada deixar de ler o prefixo do cache.
- O prefixo só é reaproveitado entre chamadas a menos de 5 minutos uma da outra; com o volume do relato (cerca de
  1.200 chamadas por dia), isso cobre praticamente todas.

## Evidência

- Suíte: `inc04-prefixo-no-cache-do-provider` (FAIL na baseline com `cached_tokens = 0`; PASS agora, com a segunda
  chamada lendo 1.408 tokens do cache) e `inc04-data-e-hora-no-prompt` (em development, o trace da chamada mostra
  «Data e hora atual» com a data de hoje).
- `curl -s "localhost:8090/admin/calls?last=10"` depois de duas perguntas: `answer 1658 cached 0` e
  `answer 1656 cached 1408`.
