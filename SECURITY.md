# Política de segurança

Este projeto lê dados bancários pessoais, então falhas de segurança importam.

## Como reportar uma vulnerabilidade

- Use **Security → Report a vulnerability** neste repositório, que abre um relato privado.
- Se essa opção não aparecer, abra uma issue com o título "Contato de segurança" e **sem** detalhes
  técnicos: eu respondo para combinarmos um canal privado.

**Não publique** em issues, pull requests ou prints: Client Secret, itemIds, extratos, números de conta,
CPF ou qualquer dado bancário real. Use valores fictícios.

## O que o projeto promete

- Só `GET` na API da Pluggy, mais o `POST /auth` que troca as credenciais por uma chave de 2 horas.
- Nenhuma ferramenta move dinheiro nem altera conexões.
- O servidor só aceita `https://api.pluggy.ai` (e `127.0.0.1`, para testes) como destino.
- O servidor não tem telemetria.

## O que fica fora do alcance

- O que as ferramentas devolvem entra na conversa com o Claude e é processado pelo serviço do Claude.
- A segurança do seu computador e do arquivo `~/.config/pluggy-mcp/.env` (use `chmod 600`).
- A segurança da Pluggy, do MeuPluggy e dos bancos.
