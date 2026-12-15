# Arquitetura

```
web  ->  services  ->  domain
              |
              +----->  db (SQLite)
              +----->  market (opcional)
```

| Camada | Responsabilidade | Não pode importar |
| --- | --- | --- |
| `domain/` | Dinheiro, datas, posições, retorno. Puro | banco, serviços, web, bibliotecas de UI |
| `db/` | Modelos, conexões, migrações, trava | serviços, web |
| `services/` | Casos de uso, validação, transações | web, Dash |
| `market/` | Fonte de cotações atrás de um `Protocol` | (carregada sob demanda) |
| `web/` | Dash: lê a entrada, chama um serviço, mostra | SQLAlchemy, sqlite3, modelos |

`tests/unit/test_architecture.py` faz valer essas regras.

## Invariantes

1. **O SQLite é a única verdade.** O navegador guarda filtros, o formulário aberto e um token de revisão
   (`época:revisão`). Nenhum callback grava uma lista de registros vinda do navegador.
2. **Números exatos.** Dinheiro em centavos inteiros, preços em micro-reais inteiros, cálculo com `Fraction`.
   `float` só na série de retorno e nos gráficos.
3. **Escritas seguras.** Cada criação leva um UUID do formulário (clique duplo não duplica). Cada edição ou exclusão
   leva `(época, id, versão)`: se algo mudou desde que a tela leu, a escrita é recusada. Preços e eventos não têm
   versão: a exclusão leva o valor que a tela mostrava, e um preço manual não é trocado sem ser excluído antes.
   A época de um formulário vem de quando ele abriu e nunca é renovada pela consulta periódica.
4. **Nunca vendido a descoberto.** Toda mudança em operação ou evento refaz a linha do tempo do ativo na mesma
   transação.
5. **Rede só por clique**, com o provedor habilitado. A busca acontece fora da transação e cada ativo muda inteiro
   ou não muda.
6. **Preços como negociados.** Eventos são frações exatas aplicadas à quantidade. Preço ajustado do provedor é
   desfeito na entrada, até onde a fonte informa os eventos (veja o limite no README).

## Cálculos

- **Ordem no mesmo dia:** eventos, compras, vendas.
- **Preço médio:** vendas não o alteram. Um evento muda a quantidade, não o custo. A fração que sobra é realizada
  contra o dinheiro recebido por ela.
- **Preço de marcação:** o fechamento mais recente ou o preço de uma operação mais recente, convertido se houve
  evento depois dele.
- **Retorno ponderado pelo tempo:** em dia com compra há dois períodos. Antes: ações que já existiam, ao preço da
  compra, sobre o fechamento anterior. Depois: `(fechamento + vendas) / (esse valor + compras)`. Assim um aporte
  não dilui nem amplia o ganho que já existia. Venda reinvestida no mesmo dia não é aporte quando existe uma ordem possível em que ela pagou a compra (em cada ticker, compras vêm antes de vendas). Fração de evento sem
  dinheiro informado conta a preço de mercado no retorno.
- **Caixa:** saldo inicial + lançamentos realizados + operações que movimentam o caixa, só de datas entre o saldo
  inicial e hoje (`services/cash.py`). Operação não é receita nem despesa.
- **Períodos** terminam no dado mais recente, não em hoje, para cotações antigas continuarem visíveis.

## Concorrência

Um processo por pasta de dados (trava de arquivo) e um lock que serializa as sessões nesse processo. Escritas
usam `BEGIN IMMEDIATE`. A restauração usa esse lock e a API de backup do SQLite, sem substituir o arquivo, e
troca a época para invalidar abas antigas. As abas consultam a revisão a cada 5 segundos.

## Segurança

Ameaças consideradas: um site malicioso aberto no mesmo navegador (CSRF, DNS rebinding) e a rede local.

- Escuta em loopback, sem modo debug.
- `Host` em lista fixa, com porta; `Origin` exato e JSON em todo POST.
- CSP sem origem externa e sem `unsafe-eval`; scripts inline só por hash.
- MCP, WebSocket e armazenamento compartilhado do Dash desligados de forma explícita.
- Fora do escopo: outros programas rodando na sua conta e outros containers na mesma rede. Eles podem forjar
  cabeçalhos, e não há login.

## Como adicionar

- **Regra de cálculo:** `domain/`, com teste em `tests/unit`.
- **Operação:** função em `services/` que recebe `Database` e abre uma transação.
- **Tela:** módulo em `web/pages/` com `layout(ctx)` e `register(app, ctx)`, registrado em `PAGES` de `web/app.py`.
  Callback de botão começa com `require_click`: o Dash também dispara quando o botão é montado.
- **Coluna:** modelo e migração juntos (veja [DATA.md](DATA.md)).
