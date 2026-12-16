# MyBudget

Finanças pessoais e carteira de ações da B3, em Python, com banco de dados local. Funciona sem internet e nada sai
do seu computador, a menos que você habilite e clique em "Atualizar cotações".

## Começar

Requisitos: macOS ou Linux e [uv](https://docs.astral.sh/uv/) (o uv baixa o Python 3.13).

```bash
git clone https://github.com/carlosost/finn_book.git
cd finn_book
make sync     # instala
make serve    # abre em http://127.0.0.1:8050
```

Para atualizar: `git pull --ff-only && make sync`. Um backup é feito antes de qualquer migração.

O app começa vazio, com categorias padrão. Antes de lançar, informe em **Configurações > Saldo inicial** quanto
havia em caixa. Para experimentar com dados de exemplo, pare o servidor e rode
`make demo` (só funciona em banco vazio). Para testar sem misturar com seus dados:

```bash
.venv/bin/python -m finn_book --data-dir /caminho/demo demo
.venv/bin/python -m finn_book --data-dir /caminho/demo serve --port 8051
```

## O que o app faz

| Tela | Funções |
| --- | --- |
| Painel | Saldo em caixa, a receber, a pagar, projetado, carteira; gráficos com filtros |
| Lançamentos | Receitas e despesas: criar, editar, excluir, marcar pago ou pendente |
| Categorias | Criar, renomear, excluir (bloqueado enquanto estiver em uso) |
| Investimentos | Posições, preço médio, resultado, retorno × IBOV, setores, operações, preços, desdobramentos |
| Configurações | Saldo inicial, backup, restauração, local dos dados |

### Como digitar valores

Vírgula é decimal e ponto é só milhar: `1.500` são mil e quinhentos reais, `1500,50` e `1.500,50` são válidos,
e `1000.50` é recusado em vez de adivinhado.

### Como o caixa é calculado

```
caixa = saldo inicial
      + receitas recebidas - despesas pagas
      + vendas - compras (operações com "Movimenta o caixa" ligado)
      + dinheiro recebido por frações
```

- Só conta o que tem data entre o dia do saldo inicial e hoje. O que veio antes já está no saldo inicial.
- Desligue "Movimenta o caixa" para posições que você já tinha ao começar.
- Comprar ação não é despesa: o dinheiro muda de lugar e o patrimônio fica igual (com preços de mais de
  duas casas, cada operação pode arredondar até meio centavo).
- Dinheiro por frações conta no dia em que foi recebido.
- Lance taxas de corretagem como despesa e proventos como receita, para o caixa bater com o extrato.
- Data futura é sempre pendente.

### Como digitar tickers

`PETR4F`, do mercado fracionário, é gravado como `PETR4`: é a mesma ação.

### O que o app não faz

- Resultado e preço médio **não servem para imposto de renda**: não há taxas, proventos nem custo de bonificação.
- O retorno da carteira é só de preço. O IBOV inclui proventos.
- A composição do IBOV em Setores é um retrato de cerca de 2023 e não se atualiza.
- "Fixo" é um marcador. Não cria lançamentos repetidos.
- Não há login, perfis, orçamentos nem importação de extratos.

## Cotações (opcional)

```bash
make serve-quotes         # sem Docker
make docker-up QUOTES=1   # no Docker
```

Habilita o botão em Investimentos > Preços e eventos. A fonte é o Yahoo Finance via
[yfinance](https://ranaroussi.github.io/yfinance/): não oficial, para uso pessoal, sujeita aos termos do Yahoo.
Os tickers da carteira são enviados ao Yahoo só quando você clica. Se a busca de um ativo falhar, nada dele muda.
Preços manuais sempre funcionam e nunca são sobrescritos.

Limite da fonte: o Yahoo também ajusta o histórico por eventos que não informa (subscrições, cisões), então preços
anteriores a eles ficam diferentes do negociado. Exemplo real: MGLU3 antes de 2024 vem cerca de 6,5% abaixo. O valor
atual e os eventos informados (desdobramentos, grupamentos, bonificações) não sofrem com isso. Confira os eventos
importados em Preços e eventos: o dinheiro recebido por frações não vem da fonte.

## Backup

- Pela tela: Configurações > Baixar backup.
- Pelo terminal: `make backup` (pode rodar com o app aberto).
- Automático: em até 30 segundos depois de cada mudança e ao fechar o app (Ctrl-C, `make stop`, terminal fechado).
  Guarda as 30 cópias mais recentes, a mais completa de cada dia, 30 dias e 12 meses. Se falhar, um aviso vermelho
  aparece no app e, se for ao fechar, no terminal.
  Fica no mesmo disco, então baixe cópias.
  Com `make start`, ou com `nohup make serve` depois que o endereço aparecer em `nohup.out`, fechar o terminal não
  para o app. Essas regras não valem se o `make serve` foi chamado por outro make. No macOS, o app também pode não
  parar se entrada, saída e erro foram todos redirecionados.
- Ao recuperar, o app mostra o que cada backup contém e não sugere um vazio se houver um com dados.
- Se o banco sumir de uma pasta já usada ou ficar ilegível, o app não abre um vazio: mostra os comandos para
  restaurar ou começar do zero, já apontando para a pasta certa. Se a pasta inteira for apagada, não há como saber
  que existia: por isso, baixe cópias.
- Restaurar: pela tela ou com `make restore FILE=arquivo.db` (app parado). Um backup de segurança é criado antes.

Detalhes em [docs/DATA.md](docs/DATA.md).

## Comandos

`make` lista todos. Os principais:

| Comando | O que faz |
| --- | --- |
| `make serve` | Inicia em primeiro plano |
| `make start` / `stop` / `status` / `logs` | Segundo plano; `stop` só encerra o processo que o `start` criou e espera o último backup |
| `make check` | Lint, tipos, testes com cobertura e auditoria de vulnerabilidades |
| `make e2e-install` e `make e2e` | Testes em navegador real |
| `make docker-up` / `docker-down` | Container, com dados em volume |
| `make docker-backup` | Backup dentro do volume |

Use `PORT=9100` para trocar a porta: `make serve PORT=9100`. A busca de cotações só grava o fechamento do dia
depois das 18:30 (horário de São Paulo).

## Docker

`make docker-up` publica só em `127.0.0.1` e guarda os dados no volume `finn-book_data`. `docker compose down -v`
**apaga** esse volume. Os dados do Docker são separados dos de `make serve`. Não publique a porta na rede: não há
login, e outros containers na mesma rede Docker conseguem acessar o app.

## Configuração

| Variável | Padrão | Uso |
| --- | --- | --- |
| `FINN_DATA_DIR` | veja [docs/DATA.md](docs/DATA.md) | Pasta do banco e dos backups; use outra ao desenvolver |
| `FINN_PORT` | `8050` | Porta |
| `FINN_PUBLIC_PORT` | igual a `FINN_PORT` | Porta vista pelo navegador, se houver mapeamento |
| `FINN_HOST` | `127.0.0.1` | Endereço de escuta; mude só em container |

## Documentação

- [Como contribuir](CONTRIBUTING.md)
- [Segurança](SECURITY.md)
- [Mudanças por versão](CHANGELOG.md)
- [Arquitetura](docs/ARCHITECTURE.md)
- [Dados, backup e migrações](docs/DATA.md)
- [Revisão do projeto original e correções](docs/REVIEW.md) (em inglês)

## Créditos

- O projeto nasceu de tutoriais da Asimov Academy (MyBudget e Stocks Monitor).
- [Dash, Plotly](https://plotly.com/), [Dash AG Grid](https://github.com/plotly/dash-ag-grid) e
  [Bootstrap 5.3.8](https://getbootstrap.com/) (MIT, licença incluída junto do CSS).

## Licença

O código deste app é distribuído sob a [licença MIT](LICENSE). Ela **não** cobre material de terceiros:

- O conteúdo do projeto original, visível no histórico e na tag `baseline` (código, imagens e planilhas dos
  tutoriais, a biblioteca tvdatafeed e o histórico de preços).
- Cotações reais do TradingView presentes no histórico anterior à 1.0.0 (inclusive em versões antigas de
  `src/finn_book/demo/prices.csv`), sujeitas aos [termos do TradingView](https://www.tradingview.com/policies/).
- `src/finn_book/demo/ibov_weights.csv`, composição do índice, que pertence à B3.
- `src/finn_book/web/assets/00-bootstrap.min.css`, sob a licença MIT do Bootstrap, incluída na mesma pasta.

Os lançamentos, as operações e os preços da demonstração são fictícios e não descrevem uma pessoa nem o mercado real.
