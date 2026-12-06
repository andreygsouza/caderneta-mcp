# caderneta-mcp

[![tests](https://github.com/andreygsouza/caderneta-mcp/actions/workflows/test.yml/badge.svg)](https://github.com/andreygsouza/caderneta-mcp/actions/workflows/test.yml)

**Página do projeto:** https://andreygsouza.github.io/caderneta-mcp/

**English:** a read-only [MCP](https://modelcontextprotocol.io) server (single Python file) that lets
Claude Code, Claude Desktop or any MCP client read your own Brazilian bank accounts, credit-card
bills and investments through [MeuPluggy](https://meu.pluggy.ai) (Open Finance Brasil). Personal use,
no tool can move money. Setup steps below are in Portuguese; the code and tool descriptions are
self-explanatory. Unofficial: not affiliated with or endorsed by Pluggy.

**Português:** servidor MCP somente leitura, em um único arquivo (`pluggy_mcp.py`), que lê suas contas,
cartões, faturas e investimentos pelo MeuPluggy (Open Finance Brasil). Projeto **não oficial**, sem
ligação com a Pluggy. Não existe ferramenta que mova dinheiro nem que altere conexões.

## 1. Conectar os bancos no MeuPluggy (uma vez)

Segue o guia oficial de uso pessoal da Pluggy.

1. Crie a conta em https://meu.pluggy.ai e conecte cada banco (BB, Nubank, XP). Cada banco é
   autorizado separadamente.
2. Entre no Dashboard da Pluggy com a mesma conta. Se você usa seleção de conectores, ative o
   MeuPluggy em Customization → Connectors → Direct Connectors (grupo Personal).
3. Applications → crie uma aplicação → Demo → **Connect Account** → escolha **MeuPluggy** (não o
   banco) e entre com sua conta MeuPluggy. Cada banco conectado vira um *item*.
4. Anote:
   - o **itemId** de cada banco (Demo → Connected Items);
   - o **Client ID** (linha da aplicação em Applications);
   - o **Client Secret**, que aparece uma única vez ao ser gerado. Se perdeu, gere outro.

Limites do MeuPluggy: uso pessoal, até 5 conexões, atualização automática a cada 24 h (não dá
para forçar), consentimento de 1 ano. Para renovar, repita o passo 3; depois de reautorizar, o
item pode ganhar outro id, então atualize o `PLUGGY_ITEMS`.

## 2. Configurar as credenciais (fora do chat)

```bash
mkdir -p ~/.config/pluggy-mcp && chmod 700 ~/.config/pluggy-mcp
cat > ~/.config/pluggy-mcp/.env <<'EOF'
PLUGGY_CLIENT_ID=cole-aqui
PLUGGY_CLIENT_SECRET=cole-aqui
PLUGGY_ITEMS=bb=ITEM_ID_DO_BB,nubank=ITEM_ID_DO_NUBANK,xp=ITEM_ID_DA_XP
EOF
chmod 600 ~/.config/pluggy-mcp/.env
```

Os apelidos (`bb`, `nubank`, `xp`) são livres e é com eles que o Claude escolhe a conexão.
Não cole o Client Secret em nenhum chat.

## 3. Testar

Instale o `uv` (https://docs.astral.sh/uv/) e rode:

```bash
uv run pluggy_mcp.py status
```

Deve listar cada conexão com `status: UPDATED` e os dias que faltam para o consentimento vencer.
Sem o `uv`: `pip install "mcp>=1.2" httpx` e `python3 pluggy_mcp.py status`.

<img src="docs/img/terminal-status.png" alt="Saída do comando status com duas conexões em UPDATED e 364 dias de consentimento" width="720">

*Imagens deste README usam dados fictícios, gerados contra uma API simulada. Nenhum dado real aparece.*

## 4. Usar com o Claude

**Claude Code** (na sua máquina):

```bash
claude mcp add caderneta --scope user -- uv run /caminho/completo/pluggy_mcp.py serve
```

**Claude Desktop** (`claude_desktop_config.json`; use o caminho absoluto do `uv`, de `which uv`, porque
apps gráficos não herdam o `PATH` do shell):

```json
{ "mcpServers": { "caderneta": { "command": "/caminho/completo/uv", "args": ["run", "/caminho/completo/pluggy_mcp.py", "serve"] } } }
```

<img src="docs/img/claude-code-setup.png" alt="claude mcp add e claude mcp list mostrando caderneta conectado" width="720">

Depois de registrar, **reinicie a sessão do Claude Code** (ou feche e abra o Claude Desktop por completo,
saindo também da bandeja do sistema): o app só carrega os servidores MCP ao abrir.

Este servidor roda na sua máquina (stdio). Ele funciona no Claude Code e no Claude Desktop, mas
**não aparece no chat do claude.ai na web**. Para trazer os dados para uma conversa na web, gere
CSVs e envie os arquivos:

```bash
uv run pluggy_mcp.py export --out ./pluggy_export --days 120
```

Isso grava `accounts.csv`, `transactions.csv`, `bills.csv`, `investments.csv` e `loans.csv`.

## Exemplos de uso

Com o servidor registrado, pergunte em linguagem natural. O Claude escolhe a ferramenta e a conexão:

- "Rode o `caderneta_status` e me diga se alguma conexão precisa de reautorização."
- "Qual o valor da fatura do cartão que vence em 10/12 e quanto já foi pago?"
- "Liste minhas transações dos últimos 30 dias na conta do `nubank` e some os gastos por categoria."
- "Quanto tenho investido hoje por tipo (renda fixa, fundos, ações)?"
- "Quanto gastei por categoria nos últimos 30 dias?" (`caderneta_spending`)
- "Quanto gastei no iFood desde setembro?" (`caderneta_search`)
- "Quanto ainda vai cair de parcelas do cartão nos próximos meses?" (`caderneta_installments`)

<img src="docs/img/exemplo-conversa.png" alt="Conversa de exemplo: o Claude chama caderneta_bills e responde com total, valor pago e limite da fatura" width="720">

Para o Claude somar gastos, lembre que o sinal de `amount` é invertido entre conta e cartão (veja
"Estado do projeto").

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `caderneta_status` | Estado de cada conexão, última atualização e dias até o consentimento vencer |
| `caderneta_accounts` | Contas e cartões com saldo e limite (`item`, `type` = BANK ou CREDIT) |
| `caderneta_transactions` | Transações de uma conta ou cartão (`account_id`, `date_from`, `date_to`, `limit`, `fields`). O sinal de `amount` é invertido entre conta e cartão |
| `caderneta_bills` | Faturas de cartão, mais recentes primeiro (`item`, `account_id`, `limit`), com `paidAmount` |
| `caderneta_investments` | Investimentos com saldo total (`item`, `type`, `fields`) |
| `caderneta_loans` | Empréstimos e financiamentos, quando o banco compartilha |
| `caderneta_spending` | Gastos e entradas somados por categoria ou mês (`group_by`), com o sinal corrigido e sem contar duas vezes o pagamento de fatura nem movimentos entre contas próprias |
| `caderneta_search` | Busca em todas as contas e cartões de uma vez (`text`, `category`, `min_amount`, `max_amount`, datas), com `direction` (out/in) e totais |
| `caderneta_installments` | Compras parceladas no cartão e quanto ainda vai cair nos próximos meses (estimativa) |

**Frescor dos dados:** as respostas de contas, faturas, investimentos, empréstimos e das três análises
trazem `as_of` (última atualização de cada conexão) e `warnings` quando o dado tem mais de 36 h ou a
conexão não está `UPDATED`. O MeuPluggy só atualiza a cada 24 h.

**Respostas menores:** `accounts`, `transactions`, `investments`, `loans` e `search` aceitam `fields`
(nomes separados por vírgula, por exemplo `date,description,amount`).

## Problemas comuns

- **As ferramentas não aparecem:** o app só carrega servidores MCP ao abrir. Reinicie a sessão do Claude
  Code, ou feche o Claude Desktop por completo (inclusive na bandeja) e use o caminho absoluto do `uv`.
- **Falha na autenticação (401):** Client ID ou Client Secret errados; gere outro Secret no Dashboard.
- **itemId inválido em PLUGGY_ITEMS:** use `apelido=UUID`, separados por vírgula.
- **Status LOGIN_ERROR, ERROR ou OUTDATED:** reautorize o banco no MeuPluggy e atualize o itemId se mudou.
- **Dados velhos:** o MeuPluggy atualiza a cada 24 h; veja `as_of` e `warnings` na resposta.

A lista completa e as perguntas frequentes estão na [página do projeto](https://andreygsouza.github.io/caderneta-mcp/).
Veja também o [histórico de mudanças](CHANGELOG.md) e a [política de segurança](SECURITY.md).

## Segurança

- Só `GET` na API da Pluggy, mais o `POST /auth` que troca suas credenciais por uma chave de 2 h.
- O número da conta volta mascarado e o CPF não é retornado.
- Mantenha as credenciais no arquivo `.env` com `chmod 600`. Evite `claude mcp add -e`, que grava
  o segredo em texto puro em `~/.claude.json`.
- Revogue o acesso quando quiser em https://meu.pluggy.ai. Apagar a conta MeuPluggy encerra a
  autorização na hora.
- A API antiga `GET /transactions` será removida depois de 31/12/2026; este servidor já usa
  `GET /v2/transactions` (paginação por cursor).

## Estado do projeto

**Testes automatizados** (`python -m pytest`) rodam contra uma API simulada, com `mcp` 1.x e 2.x:
paginação por cursor, consentimento vencido, erros de credencial e as seis ferramentas via stdio.
Os formatos usados nos testes de `loans` e `investments` seguem os nomes de campo reais, com valores
fictícios.

**Validado contra a API real** (dezembro de 2026, três conexões MeuPluggy de um usuário, só leitura):

- `POST /auth` devolve `apiKey`; o servidor renova a chave antes das 2 h.
- `GET /items/{id}`: `status`, `executionStatus`, `lastUpdatedAt`, `consentExpiresAt` e `connector.name`.
- `GET /accounts`: contas (`BANK`) e cartões (`CREDIT`). Em conta, `bankData` traz limite de cheque
  especial e saldo investido automaticamente; em cartão, `creditData` traz bandeira, nível, vencimento
  e pagamento mínimo.
- `GET /v2/transactions`: `results` e `next`. A página tem 500 linhas; quando há mais, `next` vem como
  query string (`?accountId=…&dateFrom=…&dateTo=…&after=…`) e o servidor a segue sem duplicar linhas
  (658 transações lidas em uma conta, `truncated` correto com `limit` 500 e 600). A API recusa
  `pageSize` e `limit` nesse endpoint.
- Nenhuma ferramenta devolve itemId (só o apelido da conexão), e o servidor não grava as URLs da API
  no log de stderr, que o Claude Desktop guarda em arquivo.
- `GET /bills`: envelope `page`/`totalPages`/`results`, com `dueDate`, `totalAmount`,
  `minimumPaymentAmount`, `financeCharges` e `payments` (o servidor soma em `paidAmount`).
- `GET /investments`: investimentos encerrados (`TOTAL_WITHDRAWAL`) vêm com saldo zero, então
  `total_balance` não é inflado por eles.
- `GET /loans`: os bancos testados devolveram empréstimos. O bloco `installments` é um objeto (não uma
  lista) e o saldo devedor fica em `payments.contractOutstandingBalance`; os campos `slim_loan` foram
  corrigidos para isso.
- Mensagens de erro e o log do servidor não carregam itemIds (os ids viram `<id>`).
- `caderneta_spending`, `caderneta_search` e `caderneta_installments`: rodaram nas três conexões. Nos
  gastos, a soma dos grupos bate com o total e nenhuma categoria interna ("Credit card payment",
  "Automatic investment", "Same person transfer", "Transfer - Internal") entra nos gastos. Nas
  parcelas, todas as sequências de parcelas vistas eram consecutivas e o intervalo entre parcelas
  foi de 23 a 51 dias (mediana 31).

**Sinal do `amount`:** em conta, saída é negativa e entrada positiva; em cartão é o contrário
(compra positiva com `type` DEBIT, pagamento ou estorno negativo com `type` CREDIT). Não some os dois
tipos sem tratar o sinal.

**Ainda incerto:**

- **Pagamento de fatura nos gastos:** o servidor descarta a categoria "Credit card payment" (conta e
  cartão). Se um cartão não estiver conectado, o pagamento dele some e o gasto desse cartão não aparece.
  No teste real, o total pago na conta e o recebido no cartão não batem, por cobertura parcial.
- **Parcelas futuras:** `caderneta_installments` supõe parcelas iguais e mensais e só olha compras com
  parcela lançada nos últimos 50 dias. O mês de cada parcela é estimado, e compras antecipadas ou
  canceladas podem aparecer até a janela vencer.
- **Categorias:** vêm do banco e variam. Os totais por categoria valem tanto quanto elas.
- **Outros formatos de `next`:** só a query string foi vista na API real. As formas URL completa e
  token solto, que o código também aceita, só foram exercitadas no simulador.
- **Limite do cartão:** um dos cartões testados veio com `creditLimit` e `availableCreditLimit`
  `null` (o banco não compartilha), então o servidor não mostra limite para ele. `balanceCloseDate`
  vem `null` nos três cartões, e `billClosingDate` falta em algumas faturas.
- **Só três bancos** (BB, Nubank, XP) foram vistos. Outros bancos podem trazer campos diferentes ou
  vazios; os produtos `loans` e `investments` variam de banco para banco.
- **Renovação do consentimento e validade das credenciais** depois do trial do Dashboard da Pluggy não
  foram observadas.
- **Claude Desktop:** o servidor sobe e responde via stdio com ambiente mínimo de app gráfico (testado
  com o caminho absoluto do `uv`); a abertura dentro do app ainda não foi conferida na interface.
  `mcp` 2.x não foi testado contra a API real.

Issues e pull requests com exemplos (sem dados pessoais!) são bem-vindos. Nunca publique
`PLUGGY_CLIENT_SECRET`, itemIds reais, extratos ou prints com dados bancários em issues. O
`.gitignore` já ignora `.env` e a pasta de exportação.

## Desenvolvimento

```bash
pip install "mcp>=1.2" httpx pytest
python -m pytest -q
```

## Licença

MIT. Veja `LICENSE`.
