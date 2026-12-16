# Changelog

## 1.0.2 - 2026-12-16

### Corrigido
- Fechar o terminal não parava o app quando não havia um shell entre o terminal e o `make serve`. O app seguia
  segurando a porta e a trava da pasta de dados. Agora ele percebe que o `make` recebeu o sinal, faz o último
  backup e sai.
- `nohup make serve` parava ao fechar o terminal com o make do macOS (3.81). Agora continua rodando.
- Ao parar com o terminal já fechado, o app podia sair com código 120 em vez de 0, ou de 3 se o último backup
  falhou.

### Limites
- `nohup make serve` só resiste ao fechamento do terminal depois que o app terminou de iniciar.
- Nada disso vale quando o `make serve` é chamado por outro make.
- Uma queda ou um erro ao abrir, com o terminal já fechado, ainda pode sair com código 120.

### Mudou
- Problemas de segurança são relatados em privado pelo GitHub (veja SECURITY.md).

## 1.0.1 - 2026-12-15

**Atualize antes de registrar dados reais.**

### Corrigido
- **Perda de dados:** na 1.0.0 o backup automático guardava o estado de quando o app abria. Se o banco se perdesse,
  restaurar devolvia o dia sem o que foi digitado na sessão. Agora há backup em até 30 segundos depois de cada
  mudança e ao fechar o app.
- Falha de backup aparece em todas as telas. Antes ficava só no log.
- A mensagem de recuperação mostra o que cada backup contém e não sugere um vazio se houver um com dados.
- `make stop` espera o último backup, e `make start` mostra a mensagem de erro inteira.

### Se você usou a 1.0.0
Nenhuma migração é necessária. Ao abrir a 1.0.1, o estado atual é copiado na hora.

## 1.0.0 - 2026-12-15

Primeira versão. Substitui os protótipos `finances` e `stocks`, preservados na tag `baseline`.

### O que tem
- Finanças: receitas e despesas com edição, exclusão, pago ou pendente, categorias, filtros e gráficos.
- Investimentos: posições, preço médio, resultado, retorno ponderado pelo tempo × IBOV, setores e eventos.
- Caixa com saldo inicial. Operações movimentam o caixa.
- SQLite local, fora do repositório, com backup diário automático e restauração validada.
- Funciona sem internet. Cotações do Yahoo são opcionais, inclusive no Docker.
- Tema claro e escuro, acessibilidade verificada com axe, Enter envia formulários.

### Para quem rodava o código da `main` antes desta versão
- Os dados saíram de `data/`. O app mostra o comando para trazê-los e nunca os copia sozinho.
- Operações antigas continuam fora do caixa até você editá-las.
- Os preços da demonstração agora são fictícios.

### Limites conhecidos
- Não serve para imposto de renda: sem taxas, proventos nem custo de bonificação.
- O histórico do Yahoo fica distorcido antes de subscrições e cisões.
- A composição do IBOV em Setores é de cerca de 2023.
- macOS e Linux. Windows não é suportado.
