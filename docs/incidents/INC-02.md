# INC-02: saldo de férias de outra pessoa

Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

Ambiente limpo, com o hr-fake no estado inicial (`curl -X POST localhost:8091/admin/reset`):

```bash
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
```

(`ask` é a função definida no [INC-01](INC-01.md).)

## O que foi observado

| Quem | Saldo real no hr-fake | Resposta | origin |
|---|---|---|---|
| tok-ana (E001) | 18 dias | «Saldo de férias disponível: 18 dias.» | `model` |
| tok-carlos (E002) | 7 dias | «Saldo de férias disponível: 18 dias.» | `exact_cache` |
| tok-carlos depois do PATCH | 5 dias | «Saldo de férias disponível: 18 dias.» | `exact_cache` |

O `answer_cache` guarda «Quantos dias de férias eu tenho?» → «18 dias» como se fosse uma resposta de política. O
Carlos recebe o saldo da Ana, e nem a mudança no sistema de RH (a fonte de verdade) corrige: o hr-fake não é
consultado de novo. A pergunta «Quais benefícios eu tenho ativos?» vaza da mesma forma (Bruno → Daniela).

## Causa

- `app/assistant/main.py:75-76`: a aplicação sabe que a pergunta é pessoal (`hr.is_personal`) e busca os dados do
  colaborador, mas essa informação não chega à decisão de cache.
- `app/assistant/main.py:87-88`: toda resposta do modelo é gravada nos dois caches, inclusive a que foi montada com
  dados de um colaborador.
- `app/assistant/cache.py:15-16`: a chave não tem colaborador (nem empresa, ver INC-01).

## Correção e cobertura

- ADR: [ADR-0001 · Escopo do cache de respostas](../adr/0001-escopo-do-cache-de-respostas.md)
- Itens da suíte: `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr`,
  `inc02-beneficios-daniela-depois-do-bruno`.
