# INC-04: o custo mais que triplicou, sem nenhum erro

Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

Duas perguntas diferentes que chegam ao modelo, em sequência, com o registro do provider zerado:

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=4" | python3 -m json.tool
```

## O que foi observado

| Chamada | task | input_tokens | cached_tokens | custo (US$) |
|---|---|---|---|---|
| 1ª pergunta | answer | 1.643 | 0 | 0,0045175 |
| 2ª pergunta | answer | 1.645 | 0 | 0,0044625 |

O system prompt tem cerca de 1.440 tokens fixos (o manual do assistente), bem acima do mínimo de 1.024 do cache de
prompt do provider. Duas chamadas seguidas deveriam reaproveitar esse prefixo e pagar 10% por ele. As duas vêm com
`cached_tokens = 0`.

O `app/CHANGELOG.md` registra, em 2026-08-12, «a data e a hora atuais no início das instruções do modelo». É a
mesma data em que o custo por dia do relato salta de US$ 1,59 para US$ 5,43. Nada falhou: a resposta continua certa,
só perdeu o desconto do cache e ficou mais lenta (o provider processa o prompt inteiro de novo).

## Causa

- `app/assistant/prompt.py:66-68`: `system_prompt()` devolve `f"Data e hora atual: {now}\n\n{MANUAL}"`. O carimbo
  com segundos é a **primeira** linha do prompt, então duas chamadas nunca têm prefixo em comum: o cache de prompt é
  por prefixo, e o prefixo muda a cada chamada.

## Correção e cobertura

- ADR: [ADR-0003 · Prefixo estável do prompt](../adr/0003-prefixo-estavel-do-prompt.md)
- Itens da suíte: `inc04-prefixo-no-cache-do-provider` (a segunda chamada tem `cached_tokens >= 1024`) e
  `inc04-data-e-hora-no-prompt` (em development, o trace mostra que o modelo continua recebendo a data e a hora de
  hoje; o requisito de produto do changelog é mantido).
