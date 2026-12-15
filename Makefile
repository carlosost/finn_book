# MyBudget. `make` lists every target.

# Empty means "let the app decide" (FINN_PORT, else 8050); make PORT=9100 overrides.
PORT      ?=
SHOWN_PORT = $(or $(PORT),$(FINN_PORT),8050)
PORT_ARG   = $(if $(PORT),--port $(PORT))
PY        := .venv/bin/python
RUN_DIR   := .run
PID_FILE  := $(RUN_DIR)/server.pid
LOG_FILE  := $(RUN_DIR)/server.log
QUOTES    ?=
COMPOSE    = PORT=$(or $(PORT),8050) QUOTES=$(if $(QUOTES),1) docker compose
SCAN_IMAGE := finn-book:scan
GRYPE      := anchore/grype@sha256:661583704a253c0448ed63998b5ea2cd9d5a76ee71eedc4aed439b8ce3e93a1c
# True only while the recorded pid is alive AND is this app, so a recycled pid is never killed.
RUNNING    = [ -f $(PID_FILE) ] && ps -p "$$(cat $(PID_FILE))" -o command= 2>/dev/null | grep -q -- '-m finn_book'

.DEFAULT_GOAL := help
.PHONY: help sync serve serve-quotes start stop status logs demo backup restore new \
        lint fmt typecheck test e2e e2e-install audit check docker-up docker-down docker-logs docker-backup image-scan clean

help: ## Lista os alvos disponíveis
	@grep -hE '^[a-z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

$(PY):
	uv sync --locked

sync: ## Instala as dependências exatas do uv.lock
	uv sync --locked

serve: $(PY) ## Inicia o app em primeiro plano (Ctrl-C para parar)
	$(PY) -m finn_book serve $(PORT_ARG)

serve-quotes: ## Inicia com o botão de cotações do Yahoo habilitado
	uv sync --locked --extra quotes
	$(PY) -m finn_book serve $(PORT_ARG) --quotes

start: $(PY) ## Inicia em segundo plano (pid e log em .run/)
	@mkdir -p $(RUN_DIR)
	@if $(RUNNING); then echo "já está rodando (pid $$(cat $(PID_FILE)))"; exit 1; fi
	@nohup $(PY) -m finn_book serve $(PORT_ARG) > $(LOG_FILE) 2>&1 & echo $$! > $(PID_FILE)
	@sleep 1; n=0; \
	while $(RUNNING) && ! grep -q "MyBudget em http" $(LOG_FILE) && [ $$n -lt 120 ]; do n=$$((n + 1)); sleep 1; done; \
	if $(RUNNING) && grep -q "MyBudget em http" $(LOG_FILE); then echo "MyBudget em http://127.0.0.1:$(SHOWN_PORT)"; \
	else echo "não iniciou:"; cat $(LOG_FILE); $(RUNNING) || rm -f $(PID_FILE); exit 1; fi

stop: ## Para só o processo de `make start`, e espera o último backup
	@if $(RUNNING); then \
		kill "$$(cat $(PID_FILE))"; n=0; \
		while $(RUNNING); do \
			n=$$((n + 1)); \
			if [ $$n -gt 60 ]; then echo "ainda salvando o último backup; rode make stop de novo em instantes"; exit 1; fi; \
			sleep 1; \
		done; \
		rm -f $(PID_FILE); \
		if grep "PAROU SEM BACKUP" $(LOG_FILE); then exit 1; fi; \
		echo "parado"; \
	else rm -f $(PID_FILE); echo "nada iniciado por make start"; fi

status: ## Mostra se o app de `make start` está rodando
	@if $(RUNNING); then echo "rodando (pid $$(cat $(PID_FILE)))"; else echo "parado"; fi

logs: ## Acompanha o log do segundo plano
	@tail -f $(LOG_FILE)

demo: $(PY) ## Carrega a demonstração (só em banco vazio)
	$(PY) -m finn_book demo

backup: $(PY) ## Cria um backup na pasta de dados
	$(PY) -m finn_book backup

restore: $(PY) ## Restaura: make restore FILE=caminho.db
	@test -n "$(FILE)" || { echo "use: make restore FILE=caminho.db"; exit 1; }
	$(PY) -m finn_book restore "$(FILE)" --yes

new: $(PY) ## Começa do zero, só quando o banco sumiu
	$(PY) -m finn_book new --yes

lint: $(PY) ## Ruff (lint e formato)
	$(PY) -m ruff check .
	$(PY) -m ruff format --check src tests scripts

fmt: $(PY) ## Formata e corrige o que é seguro
	$(PY) -m ruff check --fix .
	$(PY) -m ruff format src tests scripts

typecheck: $(PY) ## Mypy estrito
	$(PY) -m mypy

test: $(PY) ## Testes com cobertura mínima de 90% em domínio e serviços
	$(PY) -m pytest -q --cov=finn_book.domain --cov=finn_book.services --cov-fail-under=90 --cov-report=term

e2e-install: $(PY) ## Baixa o Chromium dos testes de navegador
	$(PY) -m playwright install --only-shell chromium
	$(PY) scripts/fetch_axe.py

e2e: $(PY) ## Testes em navegador real
	$(PY) -m pytest -q -m e2e

audit: $(PY) ## Vulnerabilidades conhecidas nas versões travadas
	@mkdir -p $(RUN_DIR)
	@uv export --locked --all-extras --all-groups --no-emit-project --format requirements-txt -q -o $(RUN_DIR)/audit.txt
	$(PY) -m pip_audit --disable-pip --require-hashes -r $(RUN_DIR)/audit.txt --progress-spinner off

check: lint typecheck test audit ## Tudo que precisa passar antes de um commit

image-scan: ## Constrói a imagem (com cotações) e falha em CVE alto ou crítico que tenha correção
	docker build --pull --no-cache --build-arg QUOTES=1 -t $(SCAN_IMAGE) .
	docker run --rm --read-only --tmpfs /tmp --tmpfs /data:uid=10001,gid=10001 $(SCAN_IMAGE) finn-book demo
	dir=$$(mktemp -d "$${TMPDIR:-/tmp}/finn-scan.XXXXXX") && \
		trap 'rm -f "$$dir/image.tar"; rmdir "$$dir"' EXIT && \
		docker save $(SCAN_IMAGE) -o "$$dir/image.tar" && chmod 755 "$$dir" && chmod 644 "$$dir/image.tar" && \
		docker run --rm -v "$$dir:/scan:ro" $(GRYPE) docker-archive:/scan/image.tar --only-fixed --fail-on high

docker-up: ## Sobe o container, com os dados em um volume (QUOTES=1 habilita cotações)
	$(COMPOSE) up --build --detach --wait || { $(COMPOSE) logs --no-log-prefix --tail 30; exit 1; }
	@echo "MyBudget em http://127.0.0.1:$(or $(PORT),8050)"

docker-down: ## Remove o container (o volume de dados fica)
	$(COMPOSE) down

docker-logs: ## Acompanha o log do container
	$(COMPOSE) logs -f

docker-backup: ## Cria um backup dentro do volume
	$(COMPOSE) exec app finn-book backup

clean: ## Remove caches (os dados ficam fora do repositório)
	rm -rf .ruff_cache .pytest_cache .mypy_cache .hypothesis .coverage
	find src tests -type d -name __pycache__ -prune -exec rm -rf {} +
