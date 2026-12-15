# MyBudget

Projeto de um app web de análise financeira pessoal usando apenas Python com base de dados no computador do usuário.

## 🔧 Funções

- Coletar e armazenar receitas do usuário
- Coletar e armazenar despesas do usuário
- Dispor de uma página de Dashboards para análise visual sobre os dados fornecidos
- Dispor de uma página de extratos, para que possa visualizar os dados de forma mais minuciosa e completa

## 🚀 Como rodar

O projeto usa [uv](https://docs.astral.sh/uv/) para gerenciar Python e dependências.
As versões exatas ficam travadas em `uv.lock`; `pyproject.toml` é a fonte de verdade das dependências.

```bash
# instalar o uv (uma vez)
curl -LsSf https://astral.sh/uv/install.sh | sh

# rodar em desenvolvimento (uv cria o venv e instala tudo na primeira execução)
uv run python myindex.py       # http://127.0.0.1:8050

# rodar como em produção
uv run gunicorn myindex:server --bind 0.0.0.0:8050
```

### Makefile

O `Makefile` embrulha os comandos do dia a dia — `make` sozinho lista tudo:

| Alvo | O que faz |
| --- | --- |
| `make sync` | Instala/atualiza o venv conforme o `uv.lock` |
| `make dev` | Dash em modo debug com hot reload, primeiro plano |
| `make prod` | gunicorn no primeiro plano, mesmo perfil do container |
| `make serve` | gunicorn em background (pid e log em `.run/`) |
| `make stop` | Derruba o servidor de background (fallback: processo na `PORT`) |
| `make status` / `make logs` | Quem está na porta / acompanha o log |
| `make smoke` | Sobe, valida `/` e `/_dash-layout`, derruba |
| `make test` | pytest — smoke dos callbacks |
| `make lint` / `make fmt` | ruff |
| `make check` | lint + test + smoke |
| `make docker-run` / `make docker-stop` | Build + container em background / remove |
| `make clean` | Remove caches, pid e logs |

Variáveis sobrescrevíveis: `PORT` (8050), `HOST`, `WORKERS`, `THREADS`, `IMAGE`, `CONTAINER`.
Exemplo: `make serve PORT=9100`.

Comandos uv diretos:

| Comando | O que faz |
| --- | --- |
| `uv sync` | Sincroniza o venv exatamente com o `uv.lock` |
| `uv sync --locked` | Falha se o lock estiver desatualizado (usar em CI) |
| `uv add <pacote>` | Adiciona dependência ao `pyproject.toml` e atualiza o lock |
| `uv lock --upgrade` | Atualiza as versões travadas |
| `uv run ruff check .` | Lint |
| `uv export --format requirements-txt` | Gera um `requirements.txt` se algum ambiente exigir |

O Python é definido em `.python-version` (3.13) e baixado automaticamente pelo uv — não é preciso instalar Python na máquina.

## 🐳 Docker

```bash
docker build -t mybudget .
docker run --rm -p 8050:8050 mybudget
```

O build é multi-stage: o primeiro estágio resolve o venv com `uv sync --locked`, o segundo copia apenas o `.venv` e o código, roda com usuário não-root e serve via gunicorn.

## 👨‍💻 Tecnologias Utilizadas

Utilizando apenas **PYTHON** e as bibliotecas:
> - Dash 4
> - Dash Bootstrap Components / Templates
> - Plotly
> - Pandas
> - Gunicorn
>
> Gerenciamento de dependências e do interpretador: **uv**