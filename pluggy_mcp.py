#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=1.2.0", "httpx>=0.27"]
# ///
"""Servidor MCP somente leitura para o MeuPluggy (Open Finance Brasil).

Três modos:
  serve   (padrão) servidor MCP via stdio, para Claude Code / Claude Desktop
  status  mostra o estado de cada conexão (útil para testar as credenciais)
  export  grava CSVs (contas, transações, faturas, investimentos, empréstimos)

Só faz GET na API da Pluggy (mais o POST /auth que troca as credenciais por uma
chave de 2 horas). Nada aqui move dinheiro nem altera conexões.

Configuração (variáveis de ambiente ou arquivo ~/.config/pluggy-mcp/.env):
  PLUGGY_CLIENT_ID, PLUGGY_CLIENT_SECRET
  PLUGGY_ITEMS="bb=<itemId>,nubank=<itemId>,xp=<itemId>"
"""
import argparse
import csv
import functools
import json
import logging
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import httpx

DEFAULT_BASE = "https://api.pluggy.ai"
KEY_TTL = 110 * 60  # a chave da Pluggy vale 2 h; renovamos antes
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PluggyError(Exception):
    pass


def log(msg: str) -> None:
    # stdout é reservado ao protocolo MCP; avisos vão para stderr
    print(msg, file=sys.stderr)


# --------------------------------------------------------------------------
# Configuração
# --------------------------------------------------------------------------
def load_env_file() -> None:
    path = Path(os.environ.get("PLUGGY_ENV_FILE", Path.home() / ".config" / "pluggy-mcp" / ".env"))
    if not path.is_file():
        return
    if path.stat().st_mode & 0o077:
        log(f"aviso: {path} é legível por outros usuários; rode: chmod 600 {path}")
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def parse_items(raw: str) -> dict:
    items = {}
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            label, item_id = (s.strip() for s in part.split("=", 1))
        else:
            label, item_id = part[:8], part
        if not UUID_RE.match(item_id):
            raise PluggyError(f"itemId inválido em PLUGGY_ITEMS: {part!r}")
        items[label] = item_id
    return items


class Config:
    def __init__(self) -> None:
        load_env_file()
        self.client_id = os.environ.get("PLUGGY_CLIENT_ID", "").strip()
        self.client_secret = os.environ.get("PLUGGY_CLIENT_SECRET", "").strip()
        self.base = os.environ.get("PLUGGY_BASE_URL", DEFAULT_BASE).rstrip("/")
        if not (self.base == DEFAULT_BASE or self.base.startswith("http://127.0.0.1")):
            raise PluggyError("PLUGGY_BASE_URL só pode ser a API da Pluggy (ou 127.0.0.1 para testes)")
        if not self.client_id or not self.client_secret:
            raise PluggyError("Defina PLUGGY_CLIENT_ID e PLUGGY_CLIENT_SECRET (veja o README).")
        self.items = parse_items(os.environ.get("PLUGGY_ITEMS", ""))
        if not self.items:
            raise PluggyError("Defina PLUGGY_ITEMS, por exemplo: bb=<itemId>,nubank=<itemId>")


# --------------------------------------------------------------------------
# Cliente HTTP (somente leitura)
# --------------------------------------------------------------------------
class Pluggy:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.http = httpx.Client(base_url=cfg.base, timeout=30)
        self._key: Optional[str] = None
        self._key_at = 0.0

    def _auth(self) -> None:
        r = self.http.post("/auth", json={"clientId": self.cfg.client_id, "clientSecret": self.cfg.client_secret})
        if r.status_code != 200:
            raise PluggyError(f"Falha na autenticação ({r.status_code}): {r.text[:200]}")
        data = r.json()
        self._key = data.get("apiKey") or data.get("api_key")
        if not self._key:
            raise PluggyError("A resposta de /auth não trouxe a chave da API.")
        self._key_at = time.time()

    def get(self, path: str, params: Optional[dict] = None) -> Any:
        if not self._key or time.time() - self._key_at > KEY_TTL:
            self._auth()
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        for attempt in (1, 2):
            # params=None preserva a query string que já vem no caminho (cursor "next")
            r = self.http.get(path, params=clean or None, headers={"X-API-KEY": self._key})
            if r.status_code == 401 and attempt == 1:
                self._auth()
                continue
            break
        if r.status_code >= 400:
            raise PluggyError(f"GET {path} falhou ({r.status_code}): {r.text[:300]}")
        return r.json()

    def pages(self, path: str, params: dict, max_rows: int = 5000) -> list:
        rows: list = []
        page = 1
        while True:
            data = self.get(path, {**params, "page": page})
            rows += data.get("results", [])
            total_pages = int(data.get("totalPages") or 1)
            if page >= total_pages or len(rows) >= max_rows:
                return rows
            page += 1

    def transactions(self, account_id: str, date_from: str, date_to: str, limit: int) -> tuple:
        """GET /v2/transactions (paginação por cursor). Retorna (linhas, truncado)."""
        path = "/v2/transactions"
        data = self.get(path, {"accountId": account_id, "dateFrom": date_from, "dateTo": date_to})
        rows = list(data.get("results", []))
        while len(rows) < limit and data.get("next"):
            nxt = str(data["next"])
            if nxt.startswith("http"):
                nxt = nxt[len(self.cfg.base):] if nxt.startswith(self.cfg.base) else None
                if nxt is None:
                    break
                data = self.get(nxt)
            elif nxt.startswith("?"):
                data = self.get(path + nxt)
            else:
                data = self.get(path, {"accountId": account_id, "dateFrom": date_from, "dateTo": date_to, "after": nxt})
            rows += data.get("results", [])
        truncated = len(rows) > limit or bool(data.get("next"))
        return rows[:limit], truncated


_client: Optional[Pluggy] = None


def client() -> Pluggy:
    global _client
    if _client is None:
        _client = Pluggy(Config())
    return _client


# --------------------------------------------------------------------------
# Reduz o que volta ao Claude (sem CPF, sem número completo de conta)
# --------------------------------------------------------------------------
def mask(number: Any) -> Optional[str]:
    if not number:
        return None
    s = str(number)
    return "…" + s[-4:] if len(s) > 4 else s


def pick(src: dict, keys: list) -> dict:
    return {k: src[k] for k in keys if src.get(k) is not None}


def slim_account(a: dict) -> dict:
    out = pick(a, ["id", "type", "subtype", "name", "marketingName", "balance", "currencyCode"])
    out["number"] = mask(a.get("number"))
    bank = a.get("bankData") or {}
    if bank:
        out["bank"] = pick(bank, ["overdraftContractedLimit", "overdraftUsedLimit", "automaticallyInvestedBalance"])
    credit = a.get("creditData") or {}
    if credit:
        out["credit"] = pick(credit, ["brand", "level", "creditLimit", "availableCreditLimit",
                                      "balanceCloseDate", "balanceDueDate", "minimumPayment", "status"])
    return out


def slim_transaction(t: dict) -> dict:
    out = pick(t, ["id", "description", "amount", "type", "category", "status", "currencyCode", "balance"])
    out["date"] = str(t.get("date", ""))[:10]
    meta = t.get("creditCardMetadata") or {}
    if meta:
        out["card"] = pick(meta, ["installmentNumber", "totalInstallments", "purchaseDate", "billId"])
    return out


def slim_bill(b: dict) -> dict:
    out = pick(b, ["id", "dueDate", "billClosingDate", "totalAmount", "totalAmountCurrencyCode",
                   "minimumPaymentAmount", "allowsInstallments", "financeCharges"])
    payments = b.get("payments")
    if isinstance(payments, list):
        out["paidAmount"] = round(sum(float(p.get("amount") or 0) for p in payments), 2)
    return out


def slim_investment(i: dict) -> dict:
    return pick(i, ["id", "name", "code", "type", "subtype", "balance", "amount", "currencyCode", "date",
                    "dueDate", "issueDate", "purchaseDate", "rate", "rateType", "ratePeriodicity", "annualRate",
                    "lastTwelveMonthsRate", "quantity", "value", "amountOriginal", "status", "issuer"])


def slim_loan(item: dict) -> dict:
    out = pick(item, ["id", "productName", "type", "contractNumber", "contractAmount", "currencyCode", "date",
                      "dueDate", "firstInstallmentDueDate", "installmentPeriodicity", "CET", "interestRates"])
    out.update(pick(item, ["nextInstallmentAmount", "totalRemainingAmount"]))
    out.update(pick(item.get("payments") or {}, ["contractOutstandingBalance"]))
    if isinstance(item.get("installments"), dict):
        out["installments"] = pick(item["installments"], ["totalNumberOfInstallments", "paidInstallments",
                                                           "dueInstallments", "pastDueInstallments",
                                                           "contractRemainingNumber"])
    return out


# --------------------------------------------------------------------------
# Utilidades das ferramentas
# --------------------------------------------------------------------------
def resolve_items(item: Optional[str]) -> list:
    items = client().cfg.items
    if not item:
        return list(items.items())
    if item in items:
        return [(item, items[item])]
    if UUID_RE.match(item):
        return [(item[:8], item)]
    raise PluggyError(f"Conexão desconhecida: {item!r}. Opções: {', '.join(items)}")


def check_day(value: str, name: str) -> str:
    if not DATE_RE.match(value):
        raise PluggyError(f"{name} deve estar no formato AAAA-MM-DD")
    return value


def safe_tool(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (PluggyError, httpx.HTTPError) as exc:
            return {"error": str(exc)}
    return wrapper


def per_item(item: Optional[str], fetch) -> dict:
    """Roda fetch(label, item_id) em cada conexão; um erro não derruba as outras."""
    results, errors = {}, {}
    for label, item_id in resolve_items(item):
        try:
            results[label] = fetch(label, item_id)
        except (PluggyError, httpx.HTTPError) as exc:
            errors[label] = str(exc)
    out: dict = {"items": results}
    if errors:
        out["errors"] = errors
    return out


# --------------------------------------------------------------------------
# Ferramentas MCP (todas somente leitura)
# --------------------------------------------------------------------------
@safe_tool
def pluggy_status() -> dict:
    """Estado de cada conexão do MeuPluggy: status, última atualização e validade do consentimento.
    Rode antes de ler dados: se o consentimento venceu, as leituras voltam vazias."""
    def fetch(label: str, item_id: str) -> dict:
        it = client().get(f"/items/{item_id}")
        out = pick(it, ["status", "executionStatus", "lastUpdatedAt", "createdAt", "consentExpiresAt"])
        out["connector"] = (it.get("connector") or {}).get("name")
        warnings = []
        if it.get("status") in ("LOGIN_ERROR", "ERROR", "OUTDATED"):
            warnings.append(f"status {it.get('status')}: reautorize o banco no MeuPluggy")
        exp = it.get("consentExpiresAt")
        if exp:
            try:
                left = (datetime.fromisoformat(str(exp).replace("Z", "+00:00")) - datetime.now(timezone.utc)).days
                out["consent_days_left"] = left
                if left <= 30:
                    warnings.append(f"consentimento vence em {left} dias")
            except ValueError:
                pass
        if warnings:
            out["warnings"] = warnings
        return out
    return per_item(None, fetch)


@safe_tool
def pluggy_accounts(item: Optional[str] = None, type: Optional[str] = None) -> dict:
    """Contas e cartões, com saldo e limite. item = apelido da conexão (ex.: bb) ou vazio para todas.
    type = BANK (conta/investimento) ou CREDIT (cartão de crédito)."""
    if type and type.upper() not in ("BANK", "CREDIT"):
        raise PluggyError("type deve ser BANK ou CREDIT")
    return per_item(item, lambda _l, iid: [slim_account(a) for a in client().pages(
        "/accounts", {"itemId": iid, "type": type.upper() if type else None})])


@safe_tool
def pluggy_transactions(account_id: str, date_from: Optional[str] = None, date_to: Optional[str] = None,
                        limit: int = 200) -> dict:
    """Transações de UMA conta ou cartão (account_id vem de pluggy_accounts).
    Datas AAAA-MM-DD; padrão: últimos 30 dias. limit: 1 a 2000 (padrão 200).
    Atenção ao sinal de amount: em conta (BANK) saída é negativa e entrada positiva; em cartão (CREDIT)
    compra é positiva (type DEBIT) e pagamento/estorno é negativo (type CREDIT). Não some os dois tipos."""
    if not UUID_RE.match(account_id):
        raise PluggyError("account_id inválido (use o id retornado por pluggy_accounts)")
    d_to = check_day(date_to, "date_to") if date_to else date.today().isoformat()
    d_from = check_day(date_from, "date_from") if date_from else (date.today() - timedelta(days=30)).isoformat()
    rows, truncated = client().transactions(account_id, d_from, d_to, max(1, min(int(limit), 2000)))
    return {"from": d_from, "to": d_to, "count": len(rows), "truncated": truncated,
            "transactions": [slim_transaction(t) for t in rows]}


@safe_tool
def pluggy_bills(item: Optional[str] = None, account_id: Optional[str] = None, limit: int = 6) -> dict:
    """Faturas de cartão de crédito (mais recentes primeiro). Sem account_id, usa todos os cartões
    da(s) conexão(ões). limit = quantas faturas por cartão (padrão 6)."""
    n = max(1, min(int(limit), 36))

    def bills_of(acc_id: str) -> list:
        rows = client().pages("/bills", {"accountId": acc_id}, max_rows=500)
        rows.sort(key=lambda b: str(b.get("dueDate", "")), reverse=True)
        return [slim_bill(b) for b in rows[:n]]

    if account_id:
        if not UUID_RE.match(account_id):
            raise PluggyError("account_id inválido")
        return {"bills": bills_of(account_id)}

    def fetch(_label: str, iid: str) -> list:
        cards = client().pages("/accounts", {"itemId": iid, "type": "CREDIT"})
        return [{"account": slim_account(c), "bills": bills_of(c["id"])} for c in cards]
    return per_item(item, fetch)


@safe_tool
def pluggy_investments(item: Optional[str] = None, type: Optional[str] = None) -> dict:
    """Investimentos (renda fixa, fundos, ações, ETFs). type opcional:
    COE, EQUITY, ETF, FIXED_INCOME, MUTUAL_FUND, SECURITY, OTHER."""
    def fetch(_label: str, iid: str) -> dict:
        rows = client().pages("/investments", {"itemId": iid, "type": type.upper() if type else None})
        total = sum(float(r.get("balance") or 0) for r in rows)
        return {"total_balance": round(total, 2), "count": len(rows), "investments": [slim_investment(r) for r in rows]}
    return per_item(item, fetch)


@safe_tool
def pluggy_loans(item: Optional[str] = None) -> dict:
    """Empréstimos e financiamentos compartilhados pelo banco (nem todos os bancos compartilham)."""
    return per_item(item, lambda _l, iid: [slim_loan(x) for x in client().pages("/loans", {"itemId": iid})])


TOOLS = [pluggy_status, pluggy_accounts, pluggy_transactions, pluggy_bills, pluggy_investments, pluggy_loans]


def serve() -> None:
    try:  # mcp 1.x
        from mcp.server.fastmcp import FastMCP as Server
    except ImportError:  # mcp 2.x renomeou a classe
        from mcp.server.mcpserver import MCPServer as Server

    server = Server("pluggy")
    # o mcp liga o log INFO do httpx, que escreveria as URLs (com itemId e accountId) em stderr/logs do cliente
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for fn in TOOLS:
        server.tool()(fn)
    server.run()  # stdio


# --------------------------------------------------------------------------
# CLI: status e export
# --------------------------------------------------------------------------
def write_csv(path: Path, rows: list) -> None:
    fields: list = []
    for r in rows:
        for k in r:
            if k not in fields:
                fields.append(k)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields or ["vazio"], extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in r.items()})


def export(out_dir: str, days: int) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    c = client()
    d_to = date.today().isoformat()
    d_from = (date.today() - timedelta(days=days)).isoformat()
    accounts, txs, bills, invs, loans = [], [], [], [], []
    for label, iid in c.cfg.items.items():
        try:
            accs = c.pages("/accounts", {"itemId": iid})
        except (PluggyError, httpx.HTTPError) as exc:
            log(f"[{label}] contas: {exc}")
            continue
        for a in accs:
            sa = slim_account(a)
            accounts.append({"conexao": label, **{k: v for k, v in sa.items() if k != "credit"}, **(sa.get("credit") or {})})
            try:
                rows, _ = c.transactions(a["id"], d_from, d_to, 20000)
                txs += [{"conexao": label, "account_id": a["id"], "conta": a.get("name"), **slim_transaction(t)} for t in rows]
                if a.get("type") == "CREDIT":
                    bills += [{"conexao": label, "account_id": a["id"], "conta": a.get("name"), **slim_bill(b)}
                              for b in c.pages("/bills", {"accountId": a["id"]})]
            except (PluggyError, httpx.HTTPError) as exc:
                log(f"[{label}] {a.get('name')}: {exc}")
        for name, path, bucket, slim in (("investimentos", "/investments", invs, slim_investment),
                                         ("empréstimos", "/loans", loans, slim_loan)):
            try:
                bucket += [{"conexao": label, **slim(r)} for r in c.pages(path, {"itemId": iid})]
            except (PluggyError, httpx.HTTPError) as exc:
                log(f"[{label}] {name}: {exc}")
    for name, rows in (("accounts", accounts), ("transactions", txs), ("bills", bills),
                       ("investments", invs), ("loans", loans)):
        write_csv(out / f"{name}.csv", rows)
        print(f"{out / (name + '.csv')}: {len(rows)} linhas")


def main(argv: Optional[list] = None) -> None:
    parser = argparse.ArgumentParser(description="MCP somente leitura do MeuPluggy")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="servidor MCP via stdio (padrão)")
    sub.add_parser("status", help="estado das conexões")
    ex = sub.add_parser("export", help="grava CSVs")
    ex.add_argument("--out", default="pluggy_export")
    ex.add_argument("--days", type=int, default=120, help="dias de transações (padrão 120)")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "status":
            print(json.dumps(pluggy_status(), ensure_ascii=False, indent=2))
        elif args.cmd == "export":
            export(args.out, args.days)
        else:
            serve()
    except PluggyError as exc:
        log(f"erro: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
