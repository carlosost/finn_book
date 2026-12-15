# Changelog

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
