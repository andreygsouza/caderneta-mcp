# Histórico de mudanças

Formato inspirado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/).

## [0.1.0] - 2026-12-06

Primeira versão pública.

### Adicionado
- Servidor MCP somente leitura para o MeuPluggy, em um único arquivo (`pluggy_mcp.py`), com os modos
  `serve`, `status` e `export`.
- Ferramentas: `caderneta_status`, `caderneta_accounts`, `caderneta_transactions`, `caderneta_bills`,
  `caderneta_investments`, `caderneta_loans`, `caderneta_spending`, `caderneta_search` e
  `caderneta_installments`.
- `as_of` e `warnings` nas respostas quando os dados têm mais de 36 h ou a conexão não está `UPDATED`.
- Parâmetro `fields` para respostas menores.
- Testes contra uma API simulada (22) e CI com `mcp` 1.x e 2.x em Python 3.11 e 3.13.
- Página do projeto no GitHub Pages, com imagens de dados fictícios.

### Segurança
- Só `GET` na API da Pluggy, mais o `POST /auth`; nenhum itemId nas respostas, nas mensagens de erro
  nem no log do servidor.
- CPF não retornado e número de conta mascarado.

### Validado e incerto
- Validado contra a API real com BB, Nubank e XP. O que continua incerto está em "Estado do projeto", no
  README.
