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
ANY_UUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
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
            raise PluggyError(ANY_UUID.sub("<id>", f"GET {path} falhou ({r.status_code}): {r.text[:300]}"))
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


def only(rows: list, fields: Optional[str]) -> list:
    """fields = nomes de campos separados por vírgula (ex.: date,description,amount); vazio = tudo."""
    keep = {f.strip() for f in (fields or "").split(",") if f.strip()}
    return [{k: v for k, v in r.items() if k in keep} for r in rows] if keep else rows


STALE_HOURS = 36  # o MeuPluggy atualiza a cada 24 h; passou muito disso, algo travou


def stamp(out: dict, item: Optional[str]) -> dict:
    """Anota a última atualização de cada conexão e avisa se o dado está velho ou com problema."""
    as_of, warnings = {}, []
    for label, iid in resolve_items(item):
        try:
            it = client().get(f"/items/{iid}")
        except (PluggyError, httpx.HTTPError):
            warnings.append(f"{label}: não consegui checar a data da última atualização")
            continue
        if it.get("lastUpdatedAt"):
            as_of[label] = it["lastUpdatedAt"]
            try:
                last = datetime.fromisoformat(str(it["lastUpdatedAt"]).replace("Z", "+00:00"))
                hours = int((datetime.now(timezone.utc) - last).total_seconds() // 3600)
                if hours > STALE_HOURS:
                    warnings.append(f"{label}: dados de {hours} h atrás (o MeuPluggy atualiza a cada 24 h)")
            except ValueError:
                pass
        if it.get("status") != "UPDATED":
            warnings.append(f"{label}: status {it.get('status')}; os dados podem estar desatualizados")
    out["as_of"] = as_of
    if warnings:
        out["warnings"] = warnings
    return out


# --------------------------------------------------------------------------
# Ferramentas MCP (todas somente leitura)
# --------------------------------------------------------------------------
@safe_tool
def caderneta_status() -> dict:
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
def caderneta_accounts(item: Optional[str] = None, type: Optional[str] = None, fields: Optional[str] = None) -> dict:
    """Contas e cartões, com saldo e limite. item = apelido da conexão (ex.: bb) ou vazio para todas.
    type = BANK (conta/investimento) ou CREDIT (cartão de crédito).
    fields = campos separados por vírgula para a resposta ficar menor (ex.: name,balance)."""
    if type and type.upper() not in ("BANK", "CREDIT"):
        raise PluggyError("type deve ser BANK ou CREDIT")
    return stamp(per_item(item, lambda _l, iid: only([slim_account(a) for a in client().pages(
        "/accounts", {"itemId": iid, "type": type.upper() if type else None})], fields)), item)


@safe_tool
def caderneta_transactions(account_id: str, date_from: Optional[str] = None, date_to: Optional[str] = None,
                        limit: int = 200, fields: Optional[str] = None) -> dict:
    """Transações de UMA conta ou cartão (account_id vem de caderneta_accounts).
    Datas AAAA-MM-DD; padrão: últimos 30 dias. limit: 1 a 2000 (padrão 200).
    Atenção ao sinal de amount: em conta (BANK) saída é negativa e entrada positiva; em cartão (CREDIT)
    compra é positiva (type DEBIT) e pagamento/estorno é negativo (type CREDIT). Não some os dois tipos:
    para totais use caderneta_spending, que já corrige o sinal. fields = campos separados por vírgula
    (ex.: date,description,amount)."""
    if not UUID_RE.match(account_id):
        raise PluggyError("account_id inválido (use o id retornado por caderneta_accounts)")
    d_to = check_day(date_to, "date_to") if date_to else date.today().isoformat()
    d_from = check_day(date_from, "date_from") if date_from else (date.today() - timedelta(days=30)).isoformat()
    rows, truncated = client().transactions(account_id, d_from, d_to, max(1, min(int(limit), 2000)))
    return {"from": d_from, "to": d_to, "count": len(rows), "truncated": truncated,
            "transactions": only([slim_transaction(t) for t in rows], fields)}


@safe_tool
def caderneta_bills(item: Optional[str] = None, account_id: Optional[str] = None, limit: int = 6) -> dict:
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
    return stamp(per_item(item, fetch), item)


@safe_tool
def caderneta_investments(item: Optional[str] = None, type: Optional[str] = None, fields: Optional[str] = None) -> dict:
    """Investimentos (renda fixa, fundos, ações, ETFs). type opcional:
    COE, EQUITY, ETF, FIXED_INCOME, MUTUAL_FUND, SECURITY, OTHER. fields = campos separados por vírgula."""
    def fetch(_label: str, iid: str) -> dict:
        rows = client().pages("/investments", {"itemId": iid, "type": type.upper() if type else None})
        total = sum(float(r.get("balance") or 0) for r in rows)
        return {"total_balance": round(total, 2), "count": len(rows), "investments": only([slim_investment(r) for r in rows], fields)}
    return stamp(per_item(item, fetch), item)


@safe_tool
def caderneta_loans(item: Optional[str] = None, fields: Optional[str] = None) -> dict:
    """Empréstimos e financiamentos compartilhados pelo banco (nem todos os bancos compartilham).
    fields = campos separados por vírgula."""
    return stamp(per_item(item, lambda _l, iid: only([slim_loan(x) for x in client().pages(
        "/loans", {"itemId": iid})], fields)), item)


# --------------------------------------------------------------------------
# Análises somadas no servidor (o Claude não precisa somar centenas de linhas de cabeça)
# --------------------------------------------------------------------------
# pagamento de fatura e movimentos entre contas próprias: não são gasto nem renda
INTERNAL = ("credit card payment", "automatic investment", "same person transfer", "transfer - internal")


def spend_of(account_type: str, t: dict) -> float:
    """Positivo = dinheiro que saiu. Conta (BANK): saída vem negativa. Cartão (CREDIT): compra vem positiva."""
    amount = float(t.get("amount") or 0)
    return -amount if account_type == "BANK" else amount


def window(date_from: Optional[str], date_to: Optional[str], days: int) -> tuple:
    d_to = check_day(date_to, "date_to") if date_to else date.today().isoformat()
    d_from = check_day(date_from, "date_from") if date_from else (date.today() - timedelta(days=days)).isoformat()
    return d_from, d_to


def gather(item: Optional[str], d_from: str, d_to: str) -> tuple:
    """Transações de todas as contas das conexões escolhidas: ([(rótulo, conta, transação)], erros, truncou)."""
    truncated: list = []

    def fetch(label: str, iid: str) -> list:
        rows = []
        for a in client().pages("/accounts", {"itemId": iid}):
            txs, cut = client().transactions(a["id"], d_from, d_to, 20000)
            if cut:
                truncated.append(label)
            rows += [(label, a, t) for t in txs]
        return rows
    res = per_item(item, fetch)
    return [r for rows in res["items"].values() for r in rows], res.get("errors", {}), bool(truncated)


def ranked(totals: dict, counts: dict, by_key: bool) -> list:
    rows = [{"key": k, "total": round(v, 2), "count": counts.get(k, 0)} for k, v in totals.items()]
    return sorted(rows, key=(lambda r: r["key"]) if by_key else (lambda r: -r["total"]))


@safe_tool
def caderneta_spending(item: Optional[str] = None, date_from: Optional[str] = None, date_to: Optional[str] = None,
                    group_by: str = "category") -> dict:
    """Gastos e entradas somados no servidor, com o sinal já corrigido entre conta e cartão.
    group_by = category ou month. Padrão: últimos 30 dias, todas as conexões.
    Não conta duas vezes o pagamento da fatura nem movimentos entre contas próprias (investimento
    automático, transferência para você mesmo): eles saem de spending/income e aparecem em
    excluded_internal. Estornos no cartão abatem o gasto. Valores em BRL. Limite: se um cartão não
    estiver conectado, o pagamento dele sai da conta, é descartado e o gasto do cartão não aparece."""
    if group_by not in ("category", "month"):
        raise PluggyError("group_by deve ser category ou month")
    d_from, d_to = window(date_from, date_to, 30)
    rows, errors, truncated = gather(item, d_from, d_to)
    spending: dict = {}
    income: dict = {}
    counts: dict = {}
    excluded: dict = {}
    pending = 0
    for _label, a, t in rows:
        s = spend_of(a["type"], t)
        pending += t.get("status") == "PENDING"
        if str(t.get("category") or "").casefold().startswith(INTERNAL):
            e = excluded.setdefault(str(t["category"]), {"saiu": 0.0, "entrou": 0.0, "count": 0})
            e["saiu" if s > 0 else "entrou"] += abs(s)
            e["count"] += 1
            continue
        key = (t.get("category") or "Sem categoria") if group_by == "category" else str(t.get("date", ""))[:7]
        if s < 0 and a["type"] == "BANK":
            income[key] = income.get(key, 0.0) - s
        else:  # saída em conta, compra em cartão, ou estorno de cartão (negativo, abate o gasto)
            spending[key] = spending.get(key, 0.0) + s
            counts[key] = counts.get(key, 0) + 1
    out: dict = {"from": d_from, "to": d_to, "group_by": group_by, "currency": "BRL",
                 "spending_total": round(sum(spending.values()), 2), "income_total": round(sum(income.values()), 2),
                 "groups": ranked(spending, counts, group_by == "month"),
                 "income": ranked(income, {}, group_by == "month"),
                 "excluded_internal": {k: {m: round(v, 2) if m != "count" else v for m, v in e.items()}
                                       for k, e in excluded.items()},
                 "pending_transactions": pending}
    if truncated:
        out["truncated"] = True
    if errors:
        out["errors"] = errors
    return stamp(out, item)


@safe_tool
def caderneta_search(text: Optional[str] = None, category: Optional[str] = None, min_amount: Optional[float] = None,
                  max_amount: Optional[float] = None, date_from: Optional[str] = None, date_to: Optional[str] = None,
                  item: Optional[str] = None, limit: int = 100, fields: Optional[str] = None) -> dict:
    """Busca transações em TODAS as contas e cartões de uma vez. text = trecho da descrição; category =
    trecho da categoria; min_amount/max_amount comparam o valor absoluto. Padrão: últimos 90 dias.
    Cada linha traz item, account e direction (out = saiu dinheiro, in = entrou), já com o sinal
    corrigido. total_out e total_in somam TODAS as linhas encontradas (não só as devolvidas).
    limit: 1 a 500 (padrão 100), mais recentes primeiro. fields = campos separados por vírgula."""
    d_from, d_to = window(date_from, date_to, 90)
    needle = (text or "").casefold()
    cat = (category or "").casefold()
    lo = float(min_amount) if min_amount is not None else None
    hi = float(max_amount) if max_amount is not None else None
    found, total_out, total_in = [], 0.0, 0.0
    rows, errors, truncated = gather(item, d_from, d_to)
    for label, a, t in rows:
        value = abs(float(t.get("amount") or 0))
        if (needle and needle not in str(t.get("description") or "").casefold()) or \
           (cat and cat not in str(t.get("category") or "").casefold()) or \
           (lo is not None and value < lo) or (hi is not None and value > hi):
            continue
        s = spend_of(a["type"], t)
        total_out += max(s, 0.0)
        total_in += max(-s, 0.0)
        found.append({"item": label, "account": a.get("name"), "direction": "out" if s > 0 else "in",
                      **slim_transaction(t)})
    found.sort(key=lambda r: r["date"], reverse=True)
    n = max(1, min(int(limit), 500))
    out: dict = {"from": d_from, "to": d_to, "matches": len(found), "total_out": round(total_out, 2),
                 "total_in": round(total_in, 2), "transactions": only(found[:n], fields)}
    if len(found) > n:
        out["truncated"] = True
    if truncated:
        out["source_truncated"] = True
    if errors:
        out["errors"] = errors
    return stamp(out, item)


def add_months(day: date, k: int) -> str:
    y, m = divmod(day.year * 12 + day.month - 1 + k, 12)
    return f"{y:04d}-{m + 1:02d}"


@safe_tool
def caderneta_installments(item: Optional[str] = None, months: int = 12) -> dict:
    """Compras parceladas no cartão e quanto ainda vai cair nos próximos meses (month = AAAA-MM).
    Para cada compra usa a última parcela lançada e supõe parcelas iguais e mensais; o mês de cada
    parcela futura é uma estimativa (mês da última parcela lançada + 1, +2, ...), e parcela que já
    devia ter caído e não apareceu entra no mês atual. Só considera compras com parcela lançada nos
    últimos 50 dias: se a próxima não apareceu até lá, a compra provavelmente terminou ou foi antecipada.
    months: 1 a 36."""
    n = max(1, min(int(months), 36))
    # ponytail: 50 dias = maior intervalo entre parcelas visto na API real (51); se atrasar mais, vira outra janela
    d_from, d_to = window(None, None, 50)
    this_month = date.today().strftime("%Y-%m")
    rows, errors, truncated = gather(item, d_from, d_to)
    last: dict = {}
    for label, a, t in rows:
        meta = t.get("creditCardMetadata") or {}
        if a["type"] != "CREDIT" or not (meta.get("installmentNumber") and meta.get("totalInstallments")):
            continue
        key = (a["id"], t.get("description"), meta["totalInstallments"], meta.get("purchaseDate"), abs(float(t["amount"])))
        if key not in last or meta["installmentNumber"] > last[key][0]:
            last[key] = (meta["installmentNumber"], str(t["date"])[:10], label, a.get("name"))
    by_month: dict = {}
    purchases = []
    for (_aid, desc, total, purchase, amount), (number, day, label, card) in last.items():
        remaining = total - number
        if remaining <= 0:
            continue
        d = date.fromisoformat(day)
        for k in range(1, min(remaining, n) + 1):
            m = max(add_months(d, k), this_month)
            by_month[m] = by_month.get(m, 0.0) + amount
        purchases.append({"item": label, "card": card, "description": desc, "installment": f"{number}/{total}",
                          "amount": amount, "remaining": remaining, "remaining_total": round(amount * remaining, 2),
                          "last_posted": day, "last_month": max(add_months(d, remaining), this_month)})
    purchases.sort(key=lambda r: -r["remaining_total"])
    out: dict = {"currency": "BRL", "total_remaining": round(sum(p["remaining_total"] for p in purchases), 2),
                 "purchases_count": len(purchases),
                 "by_month": [{"month": m, "total": round(v, 2)} for m, v in sorted(by_month.items())],
                 "purchases": purchases[:100]}
    if truncated:
        out["truncated"] = True
    if errors:
        out["errors"] = errors
    return stamp(out, item)


TOOLS = [caderneta_status, caderneta_accounts, caderneta_transactions, caderneta_bills, caderneta_investments, caderneta_loans,
         caderneta_spending, caderneta_search, caderneta_installments]


def serve() -> None:
    try:  # mcp 1.x
        from mcp.server.fastmcp import FastMCP as Server
    except ImportError:  # mcp 2.x renomeou a classe
        from mcp.server.mcpserver import MCPServer as Server

    server = Server("caderneta")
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
            print(json.dumps(caderneta_status(), ensure_ascii=False, indent=2))
        elif args.cmd == "export":
            export(args.out, args.days)
        else:
            serve()
    except PluggyError as exc:
        log(f"erro: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
