# Segurança

## Versões com correção

A versão mais recente da `main` e a última release.

## Como relatar

Use o [relato privado do GitHub](https://github.com/carlosost/finn_book/security/advisories/new). Não publique
detalhes exploráveis em uma issue e não envie dados financeiros reais em nenhum relato.

## Modelo de ameaça

O MyBudget é um app local, de um usuário, sem login.

| Protege contra | Como |
| --- | --- |
| Sites maliciosos no mesmo navegador (CSRF, DNS rebinding) | `Host` fixo, `Origin` exato, só JSON, CSP |
| A rede local | Escuta só em loopback |
| Backup adulterado | Validação completa antes de restaurar |

| Não protege contra | O que fazer |
| --- | --- |
| Outros programas ou usuários com acesso ao seu computador | Conta própria e tela bloqueada |
| Outros containers na mesma rede Docker | Não compartilhe a rede do app |
| Roubo do disco: o banco não é criptografado | Criptografia de disco do sistema |
| Exposição da porta na internet | Não faça isso: não há login |
