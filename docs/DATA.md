# Dados, backup e migrações

## Onde ficam

`data/finn_book.db` na raiz do projeto, qualquer que seja o diretório de onde o app foi iniciado. Mude com
`FINN_DATA_DIR` ou `--data-dir`. A pasta está no `.gitignore` e fora da imagem Docker. `make clean` não a toca.
O banco não é criptografado: use a criptografia de disco do sistema.

## Tabelas

| Tabela | Conteúdo |
| --- | --- |
| `meta` | `epoch` (muda a cada restauração) e `revision` (muda a cada escrita) |
| `category` | Tipo, nome e chave normalizada, única por tipo |
| `entry` | Lançamento: categoria, data, `amount_cents`, pago, fixo, descrição |
| `asset` | Ticker, ação ou índice, setor |
| `trade` | Operação: data, lado, quantidade, `price_e6` como negociado |
| `split` | Evento: `denominator` ações antigas viram `numerator` novas |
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

Os backups não são apagados automaticamente. Guarde uma cópia fora deste computador.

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
- As 5 operações e 896 fechamentos de 01/08/2022 a 23/06/2023, da única parte íntegra do histórico original.
  TTEN3 é aproximado até 14/02/2023.
- Pesos do IBOV com a coluna corrompida reparada (soma exatamente 100).
