# Como contribuir

## Preparar

```bash
git clone https://github.com/carlosost/finn_book.git
cd finn_book
uv sync --locked --all-extras
make e2e-install
```

Ao desenvolver, use uma pasta de dados separada. Todos os clones compartilham a pasta padrão, e uma branch com
migração nova atualizaria o seu banco de verdade:

```bash
export FINN_DATA_DIR="$HOME/mybudget-dev"
```

## Mudar algo

A `main` é protegida: só entra commit que já passou no job `check`, e não aceita force push.

```bash
git switch -c minha-mudanca
# edite, com um teste que falha antes e passa depois
make check && make e2e
git commit -am "fix: ..."
git push -u origin minha-mudanca
gh pr create --fill
gh pr checks --watch

git switch main && git pull --ff-only
git merge --ff-only minha-mudanca
git push                     # o PR é marcado como merged
```

Se o `--ff-only` recusar porque a `main` andou, faça rebase da branch, envie e espere o `check` de novo.

## O que o `check` roda

| Passo | Local |
| --- | --- |
| Lint, formato, tipos, testes, cobertura, CVEs de Python | `make check` |
| Navegador e acessibilidade (WCAG 2.1 A e AA, via axe) | `make e2e` |
| Imagem Docker, com CVEs corrigíveis de gravidade alta ou crítica | `make image-scan` |

Ele também roda toda segunda-feira. Se falhar por um CVE novo, atualize o pacote em uma branch:

```bash
uv lock --upgrade-package NOME
```

## Regras

- Dinheiro e posições: leia [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) antes.
- Esquema: modelo e migração juntos, veja [docs/DATA.md](docs/DATA.md). Uma migração nunca muda um saldo sozinha.
- Nunca use dados pessoais ou cotações reais em testes ou na demonstração.
