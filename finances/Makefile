# MyBudget — atalhos de desenvolvimento e execucao.
# `make` ou `make help` lista os alvos disponiveis.

SHELL := /bin/bash

PORT       ?= 8050
HOST       ?= 127.0.0.1
WORKERS    ?= 1
THREADS    ?= 4
IMAGE      ?= mybudget
TAG        ?= latest
CONTAINER  ?= mybudget
RUN_DIR    := .run
PID_FILE   := $(RUN_DIR)/server.pid
LOG_FILE   := $(RUN_DIR)/server.log

# gunicorn com o mesmo perfil do container: 1 worker porque o app persiste
# estado em CSV no diretorio de trabalho e workers concorrentes corrompem o arquivo.
GUNICORN_ARGS := myindex:server --bind $(HOST):$(PORT) --workers $(WORKERS) --threads $(THREADS) --timeout 60

.DEFAULT_GOAL := help
.PHONY: help install sync lock upgrade dev prod serve stop logs status lint fmt check smoke export \
        test docker-build docker-run docker-stop docker-logs docker-shell docker-clean clean

## ---------------------------------------------------------------- ambiente

help: ## Lista os alvos disponiveis
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install: sync ## Alias de sync

sync: ## Cria/atualiza o .venv exatamente conforme o uv.lock (inclui dev)
	uv sync

lock: ## Regera o uv.lock a partir do pyproject.toml
	uv lock

upgrade: ## Sobe as versoes travadas no uv.lock para as mais recentes compativeis
	uv lock --upgrade
	uv sync

export: ## Gera um requirements.txt a partir do lock (para ambientes que exigem)
	uv export --format requirements-txt --no-dev --no-hashes -o requirements.txt

## ---------------------------------------------------------------- execucao

dev: ## Roda em modo dev (Dash debug + hot reload) no primeiro plano
	uv run python myindex.py

prod: ## Roda com gunicorn no primeiro plano, como em producao (Ctrl-C para parar)
	uv run gunicorn $(GUNICORN_ARGS)

serve: ## Sobe o gunicorn em background (pid/log em .run/)
	@mkdir -p $(RUN_DIR)
	@if [ -f $(PID_FILE) ] && kill -0 "$$(cat $(PID_FILE))" 2>/dev/null; then \
		echo "ja rodando (pid $$(cat $(PID_FILE))) — use 'make stop' antes"; exit 1; \
	fi
	@uv run gunicorn $(GUNICORN_ARGS) --pid $(PID_FILE) --daemon --log-file $(LOG_FILE)
	@sleep 2
	@echo "servindo em http://$(HOST):$(PORT) (pid $$(cat $(PID_FILE)))"

stop: ## Para o servidor iniciado com 'make serve' (fallback: qualquer processo na PORT)
	@if [ -f $(PID_FILE) ] && kill -0 "$$(cat $(PID_FILE))" 2>/dev/null; then \
		kill "$$(cat $(PID_FILE))" && echo "parado (pid $$(cat $(PID_FILE)))"; \
	else \
		PIDS=$$(lsof -ti tcp:$(PORT) 2>/dev/null); \
		if [ -n "$$PIDS" ]; then kill $$PIDS && echo "parado processo na porta $(PORT)"; \
		else echo "nada rodando"; fi; \
	fi
	@rm -f $(PID_FILE)

status: ## Mostra se ha algo escutando na PORT
	@lsof -i tcp:$(PORT) 2>/dev/null || echo "porta $(PORT) livre"

logs: ## Acompanha o log do servidor em background
	@tail -f $(LOG_FILE)

## ---------------------------------------------------------------- qualidade

lint: ## Lint com ruff
	uv run ruff check .

fmt: ## Corrige o que o ruff consegue corrigir com seguranca
	uv run ruff check --fix .

test: ## Testes dos callbacks (pytest)
	uv run pytest -q

smoke: ## Sobe o servidor, valida as rotas do Dash e derruba
	@$(MAKE) --no-print-directory serve
	@curl -fsS -o /dev/null -w "GET /              -> %{http_code}\n" http://$(HOST):$(PORT)/ || (($(MAKE) --no-print-directory stop) && exit 1)
	@curl -fsS -o /dev/null -w "GET /_dash-layout  -> %{http_code}\n" http://$(HOST):$(PORT)/_dash-layout || (($(MAKE) --no-print-directory stop) && exit 1)
	@$(MAKE) --no-print-directory stop

check: lint test smoke ## lint + test + smoke

## ---------------------------------------------------------------- docker

docker-build: ## Constroi a imagem
	docker build -t $(IMAGE):$(TAG) .

docker-run: docker-build ## Sobe o container em background na PORT
	@docker rm -f $(CONTAINER) >/dev/null 2>&1 || true
	docker run -d --name $(CONTAINER) -p $(PORT):8050 $(IMAGE):$(TAG)
	@echo "servindo em http://localhost:$(PORT)"

docker-stop: ## Para e remove o container
	@docker rm -f $(CONTAINER) >/dev/null 2>&1 && echo "container removido" || echo "nada rodando"

docker-logs: ## Acompanha o log do container
	docker logs -f $(CONTAINER)

docker-shell: ## Abre um shell dentro do container em execucao
	docker exec -it $(CONTAINER) /bin/bash

docker-clean: docker-stop ## Remove o container e a imagem
	@docker rmi $(IMAGE):$(TAG) >/dev/null 2>&1 && echo "imagem removida" || true

## ---------------------------------------------------------------- limpeza

clean: ## Remove caches, PID e logs locais
	rm -rf $(RUN_DIR) .ruff_cache .pytest_cache
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
