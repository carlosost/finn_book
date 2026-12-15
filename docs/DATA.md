# Dados, backup e migrações

## Onde ficam

| Sistema | Pasta |
| --- | --- |
| macOS | `~/Library/Application Support/MyBudget/` |
| Linux | `$XDG_DATA_HOME/mybudget/` ou `~/.local/share/mybudget/` |
| Docker | volume em `/data` |

Fica fora do repositório de propósito: `git clean -fdX` apaga arquivos ignorados. Mude com `FINN_DATA_DIR` ou
`--data-dir`. Todos os clones do projeto usam a mesma pasta, então use outra ao desenvolver.

Versões anteriores usavam `data/` dentro do projeto. Esses dados **nunca** são copiados sozinhos, porque podem
estar desatualizados. Se a pasta nova nunca foi usada, o app para e mostra o comando para trazê-los (o original fica
intacto) ou começar do zero. Se a pasta nova já está em uso, só avisa.
O banco não é criptografado: use a criptografia de disco do sistema.

## Tabelas

| Tabela | Conteúdo |
| --- | --- |
| `meta` | `epoch` (muda a cada restauração) e `revision` (muda a cada escrita) |
| `category` | Tipo, nome e chave normalizada, única por tipo |
| `entry` | Lançamento: categoria, data, `amount_cents`, pago, fixo, descrição |
| `asset` | Ticker, ação ou índice, setor |
| `trade` | Operação: data, lado, quantidade, `price_e6` como negociado, `from_cash` (movimenta o caixa) |
| `cash_opening` | Saldo inicial: no máximo uma linha, valor no começo do dia |
| `split` | Evento: `denominator` ações antigas viram `numerator` novas; `cash_paid_on` é quando o dinheiro das frações entrou |
| `price` | Fechamento por ativo e dia como negociado, com origem (manual, yahoo, demo) |

Valores têm `CHECK` de tipo e faixa, datas têm `CHECK` de formato real e as referências usam `RESTRICT`.

## Backup e restauração

O backup é um SQLite completo e consistente, criado pela API de backup. Não copie o `.db` na mão com o app aberto.

A restauração valida uma cópia (tamanho, integridade, referências, identificação, versão, estrutura, ausência de
gatilhos e views, tipo e faixa de cada valor, posições sem venda a descoberto), migra se for antiga, cria `backups/finn_book-antes-de-restaurar-*.db` e só então copia.
Se qualquer passo falhar, os dados atuais ficam como estavam.

Se o banco atual estiver ilegível, o app se recusa a abrir. `make restore FILE=arquivo.db` valida o backup, move
o arquivo ilegível para `backups/finn_book-*ilegivel*.db` e restaura. Pela tela o limite é 50 MB; pelo terminal
não há limite.

Há duas séries automáticas, e só elas passam por rotação:

| Arquivo | Quando | Quantos ficam |
| --- | --- | --- |
| `finn_book-recente-*.db` | Até 30 segundos depois de uma mudança, ao fechar e após `restore` e `demo` | 30 mais recentes, mais o mais completo de cada um dos últimos 30 dias e o último de cada um dos últimos 20 livros (um livro novo começa a cada `new` ou restauração), mais as cópias de antes e depois das 20 maiores quedas no número de registros |
| `finn_book-auto-AAAAMMDD.db` | O primeiro estado de cada dia | 30 dias e o primeiro de cada um dos últimos 12 meses |

A ordem entre backups vem de um número gravado em cada arquivo, não do relógio. Um arquivo trazido de fora não tem
esse número: se a data dele for mais recente que a do sugerido, a recuperação avisa. Um backup automático só vale se
passaria na restauração. Se o último, ao fechar, falhar, o app termina com código 3, avisa, e `make stop` mostra o erro.

Uma queda sem aviso (falta de energia, `kill -9`) perde no máximo os últimos 30 segundos de backup. O banco em si
continua íntegro. Os demais backups não são apagados. Guarde uma cópia fora deste computador.

Um banco ausente em pasta já usada, vazio, sem tabelas, danificado ou de outro programa não abre. `restore` e
`new` guardam o arquivo ilegível, junto com seu journal, antes de substituí-lo. Banco ocupado, sem permissão ou de
versão mais nova nunca é tratado como danificado.

Na migração para a versão com caixa (0002), as operações que já existiam ficam com "Movimenta o caixa" desligado,
para o saldo não mudar sozinho. Edite-as se saíram do caixa. Pelo mesmo motivo, dinheiro de frações já registrado
fica sem data de recebimento, fora do caixa, até você informar a data.

## Migrações

Rodam ao abrir o banco, em uma transação, depois de um backup `antes-da-migracao`. Um banco danificado, de outro
programa ou de versão mais nova é recusado sem ser alterado.

Para criar uma:

1. Altere `db/models.py`.
2. Crie `db/migrations/versions/vNNNN_descricao.py` com `down_revision` na anterior. Não importe os modelos.
3. Em `batch_alter_table`, passe `copy_from`, senão os `CHECK` se perdem.
4. Rode `make test`: modelos e migrações são comparados, inclusive os `CHECK`.

## Demonstração

Derivada dos CSVs do projeto original (tag git `baseline`):

- Os 131 lançamentos, com as categorias em uso.
- As 5 operações.
- Preços **fictícios** de 01/08/2022 a 23/06/2023, gerados por `scripts/build_demo_prices.py`: um passeio aleatório
  com semente, preso aos preços das próprias operações. Não são cotações.
- Pesos do IBOV com a coluna corrompida reparada (soma exatamente 100).
